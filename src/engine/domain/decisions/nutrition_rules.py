"""14-day adaptive nutrition adjustment rule D8 with hard BR-008 floor clamping (T-05.4).

Covers FR-014, DT-003, BR-008, SC-02, SC-05, SC-15, SC-16.
Pure domain module: deterministic, zero DB/IO/clock dependencies.
"""

from __future__ import annotations

from datetime import date
from uuid import NAMESPACE_URL, UUID, uuid5

from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.observations import AthleteProfile, NutritionGoal
from engine.domain.models.state import (
    AutonomyLevel,
    ConfidenceLevel,
    DecisionProposalDTO,
    DecisionRuleID,
    NutritionOperationalMode,
    ThreePartExplanation,
)
from engine.domain.services.nutrition_engine import (
    NutritionEvaluationResult,
    enforce_nutrition_floors,
)


def _d8_proposal_id(athlete_id: UUID, as_of_date: date, action_code: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"{athlete_id}:{as_of_date.isoformat()}:D8:{action_code}")


def evaluate_d8_nutrition_adjustment(
    profile: AthleteProfile,
    as_of_date: date,
    nutrition_eval: NutritionEvaluationResult,
    nutrition_mode: NutritionOperationalMode,
    current_target_kcal: float,
    current_target_protein_g: float,
    current_target_fat_g: float | None,
    config: AlgorithmVersionSet,
    confidence: ConfidenceLevel = ConfidenceLevel.MODERATE,
) -> DecisionProposalDTO | None:
    """D8: 14-day calorie adjustment (+/-5-8%) with DT-003 gates and BR-008 floor enforcement."""
    if nutrition_mode != NutritionOperationalMode.ACTIVE_ADAPTIVE:
        return None
    if nutrition_eval.auto_adjustment_frozen or nutrition_eval.energy_balance.scale_contradiction_flag:
        return None

    min_w = config.intval("d8.min_weight_obs_14d")
    min_n = config.intval("d8.min_nutrition_obs_14d")
    max_sigma = config.val("d8.max_tdee_sigma_kcal")
    sigma_e = nutrition_eval.energy_balance.tdee_sigma_kcal

    # Gate checks (DT-003, SC-05)
    defer_reasons: list[str] = []
    if nutrition_eval.weight_obs_14d < min_w:
        defer_reasons.append(f"weight_obs_14d={nutrition_eval.weight_obs_14d}<{min_w}")
    if nutrition_eval.nutrition_obs_14d < min_n:
        defer_reasons.append(f"nutrition_obs_14d={nutrition_eval.nutrition_obs_14d}<{min_n}")
    if sigma_e >= max_sigma:
        defer_reasons.append(f"sigma_E={sigma_e:.1f}>={max_sigma:.0f}")
    if nutrition_eval.weekly_weight_change_pct is None:
        defer_reasons.append("insufficient_weight_trend")

    if defer_reasons:
        return DecisionProposalDTO(
            proposal_id=_d8_proposal_id(profile.athlete_id, as_of_date, "DEFER_NUTRITION_ADJUSTMENT"),
            athlete_id=profile.athlete_id,
            as_of_date=as_of_date,
            rule_id=DecisionRuleID.D8,
            autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
            confidence=ConfidenceLevel.LOW,
            action_code="DEFER_NUTRITION_ADJUSTMENT",
            parameters=(
                ("defer_reasons", ";".join(defer_reasons)),
                ("tdee_sigma_kcal", round(sigma_e, 1)),
            ),
            explanation=ThreePartExplanation(
                action="Отложить плановую 14-дневную коррекцию калорийности и продолжить сбор данных.",
                data_evidence=f"Не выполнены пороги надёжности D8 ({', '.join(defer_reasons)}).",
                caveat="Коррекция при высокой неопределённости apparent TDEE повышает риск ложных колебаний калорийности.",
            ),
            causal_lint_passed=True,
            algorithm_version=config.semver,
        )

    rate = nutrition_eval.weekly_weight_change_pct
    assert rate is not None
    min_step = config.val("d8.min_step_fraction")
    max_step = config.val("d8.max_step_fraction")

    if profile.nutrition_goal == NutritionGoal.FAT_LOSS:
        low_bound, high_bound = -0.80, -0.50
    elif profile.nutrition_goal == NutritionGoal.MUSCLE_GAIN:
        low_bound, high_bound = 0.20, 0.35
    else:
        low_bound, high_bound = -0.20, 0.20

    if low_bound <= rate <= high_bound:
        clamped = enforce_nutrition_floors(
            proposed_calories_kcal=current_target_kcal,
            proposed_protein_g=current_target_protein_g,
            proposed_fat_g=current_target_fat_g,
            floors=nutrition_eval.floors,
        )
        return DecisionProposalDTO(
            proposal_id=_d8_proposal_id(profile.athlete_id, as_of_date, "HOLD_CALORIES_ON_TARGET"),
            athlete_id=profile.athlete_id,
            as_of_date=as_of_date,
            rule_id=DecisionRuleID.D8,
            autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
            confidence=confidence,
            action_code="HOLD_CALORIES_ON_TARGET",
            parameters=(
                ("proposed_kcal", clamped.calories_kcal),
                ("proposed_protein_g", clamped.protein_g),
                ("weekly_weight_change_pct", rate),
                ("apparent_tdee_kcal", round(nutrition_eval.energy_balance.apparent_tdee_kcal, 1)),
            ),
            explanation=ThreePartExplanation(
                action=f"Сохранить целевую калорийность {clamped.calories_kcal:.0f} ккал/сут и белок >= {clamped.protein_g:.0f} г.",
                data_evidence=f"Темп изменения массы ({rate:+.2f}%/нед.) находится в целевом коридоре [{low_bound:+.2f}%; {high_bound:+.2f}%] при apparent TDEE {nutrition_eval.energy_balance.apparent_tdee_kcal:.0f} ± {nutrition_eval.energy_balance.tdee_ci95_half_width_kcal:.0f} ккал.",
                caveat="Оценка отражает наблюдаемый apparent TDEE и пересматривается раз в 14 дней.",
            ),
            causal_lint_passed=True,
            algorithm_version=config.semver,
        )

    # Determine direction & step size in [5%, 8%]
    if rate > high_bound:
        # Weight moving up too fast or losing too slowly -> decrease calories
        if nutrition_eval.calorie_reduction_blocked or nutrition_eval.energy_balance.underreporting_suspect_flag:
            return DecisionProposalDTO(
                proposal_id=_d8_proposal_id(
                    profile.athlete_id, as_of_date, "BLOCK_CUT_UNDERREPORTING_SUSPECT"
                ),
                athlete_id=profile.athlete_id,
                as_of_date=as_of_date,
                rule_id=DecisionRuleID.D8,
                autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
                confidence=ConfidenceLevel.LOW,
                action_code="BLOCK_CUT_UNDERREPORTING_SUSPECT",
                parameters=(
                    ("current_kcal", round(current_target_kcal, 1)),
                    ("underreporting_suspect_flag", True),
                ),
                explanation=ThreePartExplanation(
                    action="Не снижать калорийность ниже безопасного порога и проверить точность учёта порций.",
                    data_evidence=f"Задекларированное потребление ниже 1.1×RMR при темпе массы {rate:+.2f}%/нед. (флаг вероятного недоучёта BR-008).",
                    caveat="Дальнейшее урезание рациона при вероятном недоучёте создаёт риск дефицита микронутриентов и REDs.",
                ),
                causal_lint_passed=True,
                algorithm_version=config.semver,
            )
        overshoot = rate - high_bound
        step_frac = max_step if overshoot >= 0.40 else min_step
        raw_kcal = current_target_kcal * (1.0 - step_frac)
        direction_code = "DECREASE_CALORIES"
    else:
        # rate < low_bound -> weight dropping too fast or gaining too slowly -> increase calories
        undershoot = low_bound - rate
        step_frac = max_step if undershoot >= 0.40 else min_step
        raw_kcal = current_target_kcal * (1.0 + step_frac)
        direction_code = "INCREASE_CALORIES"

    clamped = enforce_nutrition_floors(
        proposed_calories_kcal=raw_kcal,
        proposed_protein_g=current_target_protein_g,
        proposed_fat_g=current_target_fat_g,
        floors=nutrition_eval.floors,
    )
    delta_kcal = round(clamped.calories_kcal - current_target_kcal, 1)

    caveat = "Изменение целевой калорийности относится к стратегическим решениям и применяется только после вашего подтверждения."
    if clamped.was_clamped:
        caveat = (
            f"Цели ограничены физиологическими полами BR-008 ({', '.join(clamped.clamped_reasons)}). "
            + caveat
        )

    return DecisionProposalDTO(
        proposal_id=_d8_proposal_id(profile.athlete_id, as_of_date, direction_code),
        athlete_id=profile.athlete_id,
        as_of_date=as_of_date,
        rule_id=DecisionRuleID.D8,
        autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
        confidence=confidence,
        action_code=direction_code,
        parameters=(
            ("current_kcal", round(current_target_kcal, 1)),
            ("proposed_kcal", clamped.calories_kcal),
            ("delta_kcal", delta_kcal),
            ("proposed_protein_g", clamped.protein_g),
            ("was_clamped_by_br008", clamped.was_clamped),
            ("weekly_weight_change_pct", rate),
        ),
        explanation=ThreePartExplanation(
            action=f"Скорректировать целевую калорийность до {clamped.calories_kcal:.0f} ккал/сут ({delta_kcal:+.0f} ккал), белок >= {clamped.protein_g:.0f} г.",
            data_evidence=f"Темп массы за 14 дней ({rate:+.2f}%/нед.) вышел за целевой коридор [{low_bound:+.2f}%; {high_bound:+.2f}%]; apparent TDEE {nutrition_eval.energy_balance.apparent_tdee_kcal:.0f} ± {nutrition_eval.energy_balance.tdee_ci95_half_width_kcal:.0f} ккал.",
            caveat=caveat,
        ),
        causal_lint_passed=True,
        algorithm_version=config.semver,
    )
