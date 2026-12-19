"""Confidence classification (ALG-008), 3-part explanations, and causal_lint (T-05.5).

Covers FR-017, ALG-008, BR-010, NFR-008, ADR-005, SC-07.
Pure domain module: deterministic, zero DB/IO/clock dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.state import (
    ConfidenceLevel,
    DecisionProposalDTO,
    ThreePartExplanation,
)

# Forbidden causal verbs/phrases in observational insights (NFR-008, BR-010).
# Compiled case-insensitive word-boundary patterns for RU and EN.
_FORBIDDEN_CAUSAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE | re.UNICODE))
    for label, pattern in (
        ("ru:вызывает", r"\bвызыва(?:ет|ют|л|ла|ло|ли)\b"),
        ("ru:приводит_к", r"\bпривод(?:ит|ят)\s+к\b"),
        ("ru:привел_к", r"\bприв[её]л(?:а|о|и)?\s+к\b"),
        ("ru:является_причиной", r"\bявля(?:ется|ются)\s+причиной\b"),
        ("ru:причина_в", r"\bпричина\s+в\b"),
        ("ru:обусловлено", r"\bобусловлен(?:о|а|ы)?\b"),
        ("ru:доказывает", r"\bдоказыва(?:ет|ют)\b|\bдоказан(?:о|а|ы)?\b"),
        ("ru:гарантирует", r"\bгарантиру(?:ет|ют)\b"),
        ("en:causes", r"\bcaus(?:es|ed|ing)\b"),
        ("en:leads_to", r"\b(?:leads?|led)\s+to\b"),
        ("en:proves", r"\bprov(?:es|ed|en)\b"),
        ("en:guarantees", r"\bguarantees?\b"),
        ("en:is_the_cause_of", r"\bis\s+the\s+cause\s+of\b"),
    )
)


@dataclass(frozen=True, slots=True)
class CausalLintResult:
    """Result of checking observational text against causal hygiene rules (NFR-008, BR-010)."""

    passed: bool
    violations: tuple[str, ...]


def evaluate_confidence_level(
    shrinkage_weight: float,
    completeness_14d: float,
    config: AlgorithmVersionSet,
    tdee_sigma_kcal: float | None = None,
    weekend_mnar_flag: bool = False,
    has_contradiction: bool = False,
    uses_kbw_approximation: bool = False,
) -> ConfidenceLevel:
    """Classify recommendation confidence strictly per ALG-008 and SC-07."""
    high_w = config.val("alg008.high_confidence_w_min")
    mod_w = config.val("alg008.moderate_confidence_w_min")
    high_comp = config.val("alg008.high_confidence_completeness_min")
    high_sigma = config.val("alg008.high_confidence_sigma_e_max")
    mod_sigma = config.val("alg008.moderate_confidence_sigma_e_max")

    # LOW conditions: low shrinkage, >30% missing, weekend MNAR (SC-07), contradiction, or sigma >= 180
    if (
        shrinkage_weight < mod_w
        or completeness_14d < 0.70
        or weekend_mnar_flag
        or has_contradiction
        or (tdee_sigma_kcal is not None and tdee_sigma_kcal >= mod_sigma)
    ):
        return ConfidenceLevel.LOW

    # HIGH conditions: high shrinkage, >=80% completeness, sigma < 120, no k_bw approximation
    if (
        shrinkage_weight >= high_w
        and completeness_14d >= high_comp
        and (tdee_sigma_kcal is None or tdee_sigma_kcal < high_sigma)
        and not uses_kbw_approximation
    ):
        return ConfidenceLevel.HIGH

    return ConfidenceLevel.MODERATE


def run_causal_lint(
    text: str,
    is_verified_nof1_experiment: bool = False,
) -> CausalLintResult:
    """Check observational text for forbidden causal verbs/claims (BR-010, NFR-008, ADR-005).

    Verified N-of-1 experimental conclusions (Phase 3) are exempt from observational causal linting.
    """
    if is_verified_nof1_experiment:
        return CausalLintResult(passed=True, violations=())

    violations: list[str] = []
    for label, pattern in _FORBIDDEN_CAUSAL_PATTERNS:
        if pattern.search(text):
            violations.append(label)

    return CausalLintResult(passed=(len(violations) == 0), violations=tuple(violations))


def lint_explanation(
    explanation: ThreePartExplanation,
    is_verified_nof1_experiment: bool = False,
) -> CausalLintResult:
    """Lint all three parts (Action, Data, Caveat) of a ThreePartExplanation."""
    combined = f"{explanation.action}\n{explanation.data_evidence}\n{explanation.caveat}"
    return run_causal_lint(combined, is_verified_nof1_experiment=is_verified_nof1_experiment)


def audit_proposal_causal_hygiene(
    proposal: DecisionProposalDTO,
    is_verified_nof1_experiment: bool = False,
) -> tuple[DecisionProposalDTO, CausalLintResult]:
    """Run causal_lint on a DecisionProposalDTO and return updated DTO + lint report."""
    lint_res = lint_explanation(
        proposal.explanation,
        is_verified_nof1_experiment=is_verified_nof1_experiment,
    )
    updated = replace(proposal, causal_lint_passed=lint_res.passed)
    return updated, lint_res
