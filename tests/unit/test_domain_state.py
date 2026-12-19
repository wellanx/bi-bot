"""Unit tests for 5-domain state, operational modes, and DecisionProposalDTO (T-02.2)."""

from __future__ import annotations

import dataclasses
import unittest
from datetime import date
from uuid import uuid4

from engine.domain.models.state import (
    AccessoryExerciseState,
    AnchorExerciseState,
    AthleteOperationalModesState,
    AthleteStateSnapshot,
    AutonomyLevel,
    ChannelZone,
    ConfidenceLevel,
    DataQualityState,
    DecisionProposalDTO,
    DecisionRuleID,
    EnergyBalanceState,
    NutritionOperationalMode,
    PersonalizationPhase,
    RecoveryChannelState,
    RecoveryDomainState,
    SafetyDomainState,
    StrengthDomainState,
    ThreePartExplanation,
    TrainingOperationalMode,
)
from tests.markers import pytest


class TestDomainStateDTOs(unittest.TestCase):
    @pytest.mark.req("FR-007", "FR-013", "FR-015", "BR-002", "BR-009")
    def test_five_domain_snapshot_construction_and_no_composite_readiness(self) -> None:
        today = date(2026, 12, 18)
        aid = uuid4()

        modes = AthleteOperationalModesState(
            as_of_date=today,
            training_mode=TrainingOperationalMode.ACTIVE_ADAPTIVE,
            nutrition_mode=NutritionOperationalMode.ACTIVE_ADAPTIVE,
            phase=PersonalizationPhase.PHASE_2_ADAPTIVE,
        )
        strength = StrengthDomainState(
            as_of_date=today,
            anchors=(
                AnchorExerciseState(
                    exercise_code="barbell_back_squat",
                    anchor_series_epoch=uuid4(),
                    e1rm_kg=145.0,
                    e1rm_sigma_kg=4.2,
                    theil_sen_slope_pct_per_week=0.6,
                    theil_sen_ci90_low=0.1,
                    theil_sen_ci90_high=1.1,
                    cusum_neg=0.0,
                    pelt_changepoint_detected=False,
                    weeks_without_progress=0,
                    sample_count=12,
                ),
            ),
            accessories=(
                AccessoryExerciseState(
                    exercise_code="leg_curl",
                    last_working_weight_kg=55.0,
                    last_reps=12,
                    last_rir=2.0,
                    weekly_fractional_sets=6.0,
                ),
            ),
            weekly_muscle_volume=(("quadriceps", 12.0), ("hamstrings", 8.0)),
            session_adherence_14d=0.95,
        )
        energy = EnergyBalanceState(
            as_of_date=today,
            weight_kg_mean=80.2,
            apparent_tdee_kcal=2750.0,
            p_ww=0.09,
            p_we=0.5,
            p_ee=8100.0,
            forecast_w_14d_kg=79.5,
            forecast_w_28d_kg=78.8,
        )
        self.assertAlmostEqual(energy.tdee_sigma_kcal, 90.0)
        self.assertAlmostEqual(energy.tdee_ci95_half_width_kcal, 176.4)

        recovery = RecoveryDomainState(
            as_of_date=today,
            channels=(
                RecoveryChannelState(
                    channel_name="sleep_hours",
                    acute_value=7.4,
                    chronic_7d_mean=7.3,
                    baseline_median=7.5,
                    baseline_mad=0.4,
                    modified_z=-0.18,
                    shrinkage_weight=0.65,
                    zone=ChannelZone.GREEN,
                    consecutive_days_in_zone=5,
                ),
            ),
        )
        # BR-002: no composite readiness score field
        recovery_fields = {f.name for f in dataclasses.fields(RecoveryDomainState)}
        self.assertNotIn("readiness_score", recovery_fields)
        self.assertNotIn("composite_score", recovery_fields)

        quality = DataQualityState(
            as_of_date=today,
            completeness_14d=0.93,
            completeness_28d=0.89,
            weight_obs_14d=13,
            nutrition_obs_14d=13,
        )
        safety = SafetyDomainState(as_of_date=today)

        snapshot = AthleteStateSnapshot(
            athlete_id=aid,
            as_of_date=today,
            operational_modes=modes,
            strength=strength,
            energy_balance=energy,
            recovery=recovery,
            data_quality=quality,
            safety=safety,
        )
        self.assertEqual(snapshot.athlete_id, aid)

    @pytest.mark.req("FR-014")
    def test_energy_balance_rejects_non_psd_covariance(self) -> None:
        with self.assertRaises(ValueError):
            EnergyBalanceState(
                as_of_date=date(2026, 12, 18),
                weight_kg_mean=80.0,
                apparent_tdee_kcal=2600.0,
                p_ww=0.1,
                p_we=100.0,  # p_ww*p_ee - p_we^2 = 100 - 10000 < 0
                p_ee=1000.0,
                forecast_w_14d_kg=79.5,
                forecast_w_28d_kg=79.0,
            )

    @pytest.mark.req("FR-017", "BR-010")
    def test_decision_proposal_requires_three_part_explanation_and_d9_veto(self) -> None:
        explanation = ThreePartExplanation(
            action="Снизить целевой объём на 40% на 5 дней (реактивный deload).",
            data_evidence="Обнаружено 2 красных канала восстановления в течение 5 дней подряд.",
            caveat="Синтетический порог z-канала является инженерной эвристикой.",
        )
        proposal = DecisionProposalDTO(
            proposal_id=uuid4(),
            athlete_id=uuid4(),
            as_of_date=date(2026, 12, 18),
            rule_id=DecisionRuleID.D6,
            autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
            confidence=ConfidenceLevel.HIGH,
            action_code="propose_reactive_deload",
            parameters=(("volume_reduction_pct", 45), ("duration_days", 5)),
            explanation=explanation,
            causal_lint_passed=True,
            algorithm_version="1.0.0",
        )
        self.assertTrue(proposal.causal_lint_passed)

        with self.assertRaises(ValueError):
            DecisionProposalDTO(
                proposal_id=uuid4(),
                athlete_id=uuid4(),
                as_of_date=date(2026, 12, 18),
                rule_id=DecisionRuleID.D9,
                autonomy_level=AutonomyLevel.AUTO_TACTICAL,  # must be HARD_SAFETY_VETO
                confidence=ConfidenceLevel.HIGH,
                action_code="hard_abstention",
                parameters=(),
                explanation=explanation,
                causal_lint_passed=True,
                algorithm_version="1.0.0",
                is_veto=True,
            )


if __name__ == "__main__":
    unittest.main()
