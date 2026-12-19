"""Unit tests for Guardrails (D9) and coupled operational mode FSMs (T-05.1)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.domain.config import build_default_v1_0_0
from engine.domain.decisions.guardrails import (
    apply_guardrail_vetos,
    evaluate_guardrails_and_modes,
)
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    NutritionGoal,
    NutritionMode,
    REDsScreeningObs,
    TrainingGoal,
)
from engine.domain.models.state import (
    AutonomyLevel,
    ConfidenceLevel,
    DataQualityState,
    DecisionProposalDTO,
    DecisionRuleID,
    EnergyBalanceState,
    NutritionOperationalMode,
    PersonalizationPhase,
    RecoveryDomainState,
    ThreePartExplanation,
    TrainingOperationalMode,
)
from tests.markers import pytest


def _profile(
    age_years: int = 28,
    weight_kg: float = 78.0,
    height_cm: float = 180.0,
    is_pregnant: bool = False,
    has_ed: bool = False,
) -> AthleteProfile:
    return AthleteProfile(
        athlete_id=uuid4(),
        age_years=age_years,
        sex=BiologicalSex.MALE,
        height_cm=height_cm,
        weight_kg=weight_kg,
        training_experience_months=24,
        training_goal=TrainingGoal.POWERBUILDING,
        nutrition_goal=NutritionGoal.FAT_LOSS,
        nutrition_mode=NutritionMode.FULL,
        weekly_frequency=4,
        recorded_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
        is_pregnant=is_pregnant,
        has_eating_disorder_history=has_ed,
    )


def _dq(
    as_of: date,
    completeness_14d: float = 0.90,
    completeness_28d: float = 0.88,
    days_since_last_workout: int | None = 2,
) -> DataQualityState:
    return DataQualityState(
        as_of_date=as_of,
        completeness_14d=completeness_14d,
        completeness_28d=completeness_28d,
        weight_obs_14d=12,
        nutrition_obs_14d=12,
        days_since_last_workout=days_since_last_workout,
    )


def _recovery(as_of: date, joint_pain_alerts: int = 0) -> RecoveryDomainState:
    return RecoveryDomainState(
        as_of_date=as_of,
        channels=(),
        acute_sleep_deprivation_flag=False,
        joint_pain_alert_count_7d=joint_pain_alerts,
    )


class TestGuardrailsD9(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.as_of = date(2026, 5, 1)

    @pytest.mark.req("FR-015", "BR-001", "AC-002")
    def test_sc20_hard_abstention_for_minor_low_bmi_pregnancy_and_ed(self) -> None:
        cases = [
            _profile(age_years=17),
            _profile(weight_kg=59.5, height_cm=180.0),  # BMI 18.36 < 18.5
            _profile(is_pregnant=True),
            _profile(has_ed=True),
        ]
        for prof in cases:
            res = evaluate_guardrails_and_modes(
                profile=prof,
                as_of_date=self.as_of,
                recovery=_recovery(self.as_of),
                energy_balance=None,
                data_quality=_dq(self.as_of),
                config=self.cfg,
                days_tracked=60,
                completed_sessions=24,
            )
            self.assertEqual(res.operational_modes.nutrition_mode, NutritionOperationalMode.HARD_ABSTENTION)
            self.assertEqual(res.operational_modes.training_mode, TrainingOperationalMode.ABSTENTION)
            self.assertEqual(len(res.veto_proposals), 1)
            self.assertEqual(res.veto_proposals[0].rule_id, DecisionRuleID.D9)
            self.assertEqual(res.veto_proposals[0].autonomy_level, AutonomyLevel.HARD_SAFETY_VETO)

            # Verify D9 strictly suppresses any progression or calorie cut proposal
            prog = DecisionProposalDTO(
                proposal_id=uuid4(),
                athlete_id=prof.athlete_id,
                as_of_date=self.as_of,
                rule_id=DecisionRuleID.D3,
                autonomy_level=AutonomyLevel.AUTO_TACTICAL,
                confidence=ConfidenceLevel.HIGH,
                action_code="INCREASE_LOAD",
                parameters=(("delta_pct", 2.5),),
                explanation=ThreePartExplanation("a", "b", "c"),
                causal_lint_passed=True,
                algorithm_version=self.cfg.semver,
            )
            final = apply_guardrail_vetos([prog], res)
            self.assertEqual(len(final), 1)
            self.assertEqual(final[0].rule_id, DecisionRuleID.D9)

    @pytest.mark.req("FR-015", "BR-001", "AC-002")
    def test_sc21_reds_cluster_triggers_pause_stabilization(self) -> None:
        prof = _profile()
        reds = REDsScreeningObs(
            screening_id=uuid4(),
            athlete_id=prof.athlete_id,
            obs_date=self.as_of,
            recorded_at=datetime(2026, 5, 1, 9, 0, tzinfo=UTC),
            positive_flags_count=2,
            eating_disorder_risk_flag=False,
            flagged_domains=("low_energy", "recurring_illness"),
        )
        res = evaluate_guardrails_and_modes(
            profile=prof,
            as_of_date=self.as_of,
            recovery=_recovery(self.as_of),
            energy_balance=None,
            data_quality=_dq(self.as_of),
            config=self.cfg,
            days_tracked=50,
            completed_sessions=20,
            latest_reds_screening=reds,
        )
        self.assertEqual(
            res.operational_modes.nutrition_mode,
            NutritionOperationalMode.REDS_PAUSE_STABILIZATION,
        )
        self.assertEqual(
            res.operational_modes.training_mode,
            TrainingOperationalMode.SAFETY_RESTRICTED,
        )
        self.assertTrue(res.safety_state.reds_pause_active)

        cut = DecisionProposalDTO(
            proposal_id=uuid4(),
            athlete_id=prof.athlete_id,
            as_of_date=self.as_of,
            rule_id=DecisionRuleID.D8,
            autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
            confidence=ConfidenceLevel.HIGH,
            action_code="DECREASE_CALORIES",
            parameters=(("delta_kcal", -150),),
            explanation=ThreePartExplanation("a", "b", "c"),
            causal_lint_passed=True,
            algorithm_version=self.cfg.semver,
        )
        final = apply_guardrail_vetos([cut], res)
        self.assertEqual(len(final), 1)
        self.assertEqual(final[0].action_code, "REDS_PAUSE_STABILIZATION")

    @pytest.mark.req("FR-015", "BR-001", "BR-006")
    def test_sc22_joint_pain_and_sc03_sc04_sc08_modes(self) -> None:
        prof = _profile()

        # SC-22: Joint pain >= 5/10 twice -> SAFETY_RESTRICTED + deload_required_by_pain
        res_pain = evaluate_guardrails_and_modes(
            profile=prof,
            as_of_date=self.as_of,
            recovery=_recovery(self.as_of, joint_pain_alerts=2),
            energy_balance=None,
            data_quality=_dq(self.as_of),
            config=self.cfg,
            days_tracked=45,
            completed_sessions=16,
        )
        self.assertEqual(res_pain.operational_modes.training_mode, TrainingOperationalMode.SAFETY_RESTRICTED)
        self.assertTrue(res_pain.deload_required_by_pain)

        # SC-03: Day 10 -> Cold_Start
        res_cold = evaluate_guardrails_and_modes(
            profile=prof,
            as_of_date=self.as_of,
            recovery=_recovery(self.as_of),
            energy_balance=None,
            data_quality=_dq(self.as_of, completeness_14d=0.40),
            config=self.cfg,
            days_tracked=10,
            completed_sessions=3,
        )
        self.assertEqual(res_cold.operational_modes.phase, PersonalizationPhase.PHASE_0_COLD_START)
        self.assertEqual(res_cold.operational_modes.training_mode, TrainingOperationalMode.COLD_START)

        # SC-04: 42% completeness after cold start -> Abstention
        res_low_comp = evaluate_guardrails_and_modes(
            profile=prof,
            as_of_date=self.as_of,
            recovery=_recovery(self.as_of),
            energy_balance=None,
            data_quality=_dq(self.as_of, completeness_14d=0.42),
            config=self.cfg,
            days_tracked=30,
            completed_sessions=10,
        )
        self.assertEqual(res_low_comp.operational_modes.training_mode, TrainingOperationalMode.ABSTENTION)

        # SC-08: 25-day training pause -> calibration return (Cold_Start, PHASE_1_CALIBRATION)
        res_pause = evaluate_guardrails_and_modes(
            profile=prof,
            as_of_date=self.as_of,
            recovery=_recovery(self.as_of),
            energy_balance=EnergyBalanceState(
                as_of_date=self.as_of,
                weight_kg_mean=78.0,
                apparent_tdee_kcal=2500.0,
                p_ww=0.25,
                p_we=0.0,
                p_ee=10000.0,
                forecast_w_14d_kg=78.0,
                forecast_w_28d_kg=78.0,
                scale_contradiction_flag=True,
            ),
            data_quality=_dq(self.as_of, days_since_last_workout=25),
            config=self.cfg,
            days_tracked=70,
            completed_sessions=25,
        )
        self.assertTrue(res_pause.calibration_return_active)
        self.assertEqual(res_pause.operational_modes.training_mode, TrainingOperationalMode.COLD_START)
        self.assertIn("scale_contradiction_freeze", res_pause.operational_modes.active_veto_reasons)


if __name__ == "__main__":
    unittest.main()
