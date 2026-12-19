"""Pure domain decision engine (EP-05: Guardrails D9, rules D1-D8, confidence & causal_lint)."""

from engine.domain.decisions.guardrails import (
    GuardrailEvaluationResult,
    apply_guardrail_vetos,
    determine_personalization_phase,
    evaluate_guardrails_and_modes,
)
from engine.domain.decisions.nutrition_rules import evaluate_d8_nutrition_adjustment
from engine.domain.decisions.plateau_deload import (
    evaluate_d5_plateau_detector,
    evaluate_d6_reactive_deload,
)
from engine.domain.decisions.training_rules import (
    evaluate_d1_starting_plan,
    evaluate_d2_quarantine_confirmation,
    evaluate_d3_load_autoregulation,
    evaluate_d4_volume_titration,
    evaluate_d7_mesocycle_adaptation,
)

__all__ = [
    "GuardrailEvaluationResult",
    "apply_guardrail_vetos",
    "determine_personalization_phase",
    "evaluate_d1_starting_plan",
    "evaluate_d2_quarantine_confirmation",
    "evaluate_d3_load_autoregulation",
    "evaluate_d4_volume_titration",
    "evaluate_d5_plateau_detector",
    "evaluate_d6_reactive_deload",
    "evaluate_d7_mesocycle_adaptation",
    "evaluate_d8_nutrition_adjustment",
    "evaluate_guardrails_and_modes",
]
