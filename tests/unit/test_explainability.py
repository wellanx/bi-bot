"""Unit tests for ALG-008 confidence classification and causal_lint (T-05.5)."""

from __future__ import annotations

import unittest
from datetime import date
from uuid import uuid4

from engine.domain.config import build_default_v1_0_0
from engine.domain.decisions.explainability import (
    audit_proposal_causal_hygiene,
    evaluate_confidence_level,
    run_causal_lint,
)
from engine.domain.models.state import (
    AutonomyLevel,
    ConfidenceLevel,
    DecisionProposalDTO,
    DecisionRuleID,
    ThreePartExplanation,
)
from tests.markers import pytest


class TestExplainabilityAndCausalLint(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()

    @pytest.mark.req("FR-017", "ALG-008")
    def test_confidence_levels_and_sc07_weekend_mnar_downgrade(self) -> None:
        # HIGH confidence
        self.assertEqual(
            evaluate_confidence_level(
                shrinkage_weight=0.75,
                completeness_14d=0.90,
                config=self.cfg,
                tdee_sigma_kcal=95.0,
            ),
            ConfidenceLevel.HIGH,
        )

        # MODERATE due to streetlifting k_bw approximation or intermediate sigma_E
        self.assertEqual(
            evaluate_confidence_level(
                shrinkage_weight=0.75,
                completeness_14d=0.90,
                config=self.cfg,
                tdee_sigma_kcal=95.0,
                uses_kbw_approximation=True,
            ),
            ConfidenceLevel.MODERATE,
        )
        self.assertEqual(
            evaluate_confidence_level(
                shrinkage_weight=0.75,
                completeness_14d=0.90,
                config=self.cfg,
                tdee_sigma_kcal=150.0,
            ),
            ConfidenceLevel.MODERATE,
        )

        # SC-07: Weekend MNAR forces LOW confidence even with high shrinkage
        self.assertEqual(
            evaluate_confidence_level(
                shrinkage_weight=0.80,
                completeness_14d=0.72,
                config=self.cfg,
                tdee_sigma_kcal=100.0,
                weekend_mnar_flag=True,
            ),
            ConfidenceLevel.LOW,
        )

        # Contradiction or low shrinkage forces LOW
        self.assertEqual(
            evaluate_confidence_level(
                shrinkage_weight=0.30,
                completeness_14d=0.95,
                config=self.cfg,
            ),
            ConfidenceLevel.LOW,
        )

    @pytest.mark.req("FR-017", "BR-010", "NFR-008")
    def test_causal_lint_rejects_causal_claims_and_accepts_observational_language(self) -> None:
        bad_ru = run_causal_lint("Снижение сна вызывает падение силы и доказывает перетренированность.")
        self.assertFalse(bad_ru.passed)
        self.assertGreaterEqual(len(bad_ru.violations), 2)

        bad_en = run_causal_lint("Low sleep causes strength drop and proves fatigue.")
        self.assertFalse(bad_en.passed)
        self.assertGreaterEqual(len(bad_en.violations), 2)

        good_obs = run_causal_lint(
            "За последние 7 дней снижение сна совпадает со снижением субъективного восстановления."
        )
        self.assertTrue(good_obs.passed)
        self.assertEqual(good_obs.violations, ())

        # Verified N-of-1 experiment is exempt
        exp_ok = run_causal_lint(
            "В рамках N-of-1 эксперимента добавление углеводов приводит к росту объёма.",
            is_verified_nof1_experiment=True,
        )
        self.assertTrue(exp_ok.passed)

        # Audit updates causal_lint_passed on DecisionProposalDTO
        prop = DecisionProposalDTO(
            proposal_id=uuid4(),
            athlete_id=uuid4(),
            as_of_date=date(2026, 5, 25),
            rule_id=DecisionRuleID.D4,
            autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
            confidence=ConfidenceLevel.MODERATE,
            action_code="TITRATE_UP_VOLUME",
            parameters=(("delta", 2),),
            explanation=ThreePartExplanation(
                action="Увеличить объём на 2 подхода.",
                data_evidence="Это гарантирует рост силы.",
                caveat="Требует подтверждения.",
            ),
            causal_lint_passed=True,
            algorithm_version=self.cfg.semver,
        )
        audited, report = audit_proposal_causal_hygiene(prop)
        self.assertFalse(audited.causal_lint_passed)
        self.assertFalse(report.passed)


if __name__ == "__main__":
    unittest.main()
