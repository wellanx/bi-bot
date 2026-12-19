"""Training decision rules D1, D2, D3 (load autoregulation), D4 (volume titration), D7 (cycles) (T-05.2).

Covers FR-008, FR-009, FR-010, DT-001, ALG-003, BR-005, BR-006, OQ-006, SC-01, SC-23.
Pure domain module: deterministic, zero DB/IO/clock dependencies.
"""

from __future__ import annotations

from datetime import date
from uuid import NAMESPACE_URL, UUID, uuid5

from engine.domain.catalog import ExerciseCatalog
from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.observations import AthleteProfile, NutritionGoal
from engine.domain.models.state import (
    AutonomyLevel,
    ConfidenceLevel,
    DecisionProposalDTO,
    DecisionRuleID,
    ThreePartExplanation,
)
from engine.domain.services.training_planner import (
    ProgressionScheme,
    WeeklyTrainingPlan,
    generate_starting_plan,
    is_volume_increase_blocked_by_deficit,
)


_SCHEME_LABELS: dict[ProgressionScheme, str] = {
    ProgressionScheme.DOUBLE_PROGRESSION: "двойная прогрессия",
    ProgressionScheme.DUP_RIR_AUTOREGULATED: "волновая прогрессия по RIR",
}

_GOAL_LABELS: dict[str, str] = {
    "hypertrophy": "гипертрофия",
    "strength": "сила",
    "powerbuilding": "пауэрбилдинг",
    "streetlifting": "стритлифтинг",
}


def _rule_proposal_id(
    athlete_id: UUID, as_of_date: date, rule_id: DecisionRuleID, tag: str
) -> UUID:
    return uuid5(NAMESPACE_URL, f"{athlete_id}:{as_of_date.isoformat()}:{rule_id.value}:{tag}")


def evaluate_d1_starting_plan(
    profile: AthleteProfile,
    as_of_date: date,
    catalog: ExerciseCatalog,
    config: AlgorithmVersionSet,
) -> tuple[WeeklyTrainingPlan, DecisionProposalDTO]:
    """D1: Generate initial training plan wrapped in an auditable proposal (FR-008, DT-001)."""
    plan = generate_starting_plan(profile=profile, catalog=catalog, config=config)
    day_labels = ", ".join(d.label for d in plan.days)
    proposal = DecisionProposalDTO(
        proposal_id=_rule_proposal_id(profile.athlete_id, as_of_date, DecisionRuleID.D1, "init"),
        athlete_id=profile.athlete_id,
        as_of_date=as_of_date,
        rule_id=DecisionRuleID.D1,
        autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
        confidence=ConfidenceLevel.MODERATE,
        action_code="PROPOSE_STARTING_PLAN",
        parameters=(
            ("days_count", len(plan.days)),
            ("progression_scheme", plan.progression_scheme.value),
            ("rir_optional_weeks", plan.rir_optional_weeks),
            ("anchors_count", len(plan.anchor_codes)),
        ),
        explanation=ThreePartExplanation(
            action=f"Назначить стартовый план ({len(plan.days)} дн./нед.: {day_labels}; {_SCHEME_LABELS.get(plan.progression_scheme, 'поэтапная прогрессия')}).",
            data_evidence=f"Стаж {profile.training_experience_months} мес., цель {_GOAL_LABELS.get(profile.training_goal.value, profile.training_goal.value)}, частота {profile.weekly_frequency} дн./нед.",
            caveat="Стартовый план опирается на базовые ориентиры и будет уточняться после первых 14 дней калибровки.",
        ),
        causal_lint_passed=True,
        algorithm_version=config.semver,
    )
    return plan, proposal


def evaluate_d2_quarantine_confirmation(
    athlete_id: UUID,
    as_of_date: date,
    exercise_code: str,
    observed_value: float,
    baseline_median: float,
    config: AlgorithmVersionSet,
) -> DecisionProposalDTO:
    """D2: Request one-time user confirmation for >4 MAD outlier observation (FR-002, SC-09)."""
    return DecisionProposalDTO(
        proposal_id=_rule_proposal_id(
            athlete_id, as_of_date, DecisionRuleID.D2, f"outlier:{exercise_code}"
        ),
        athlete_id=athlete_id,
        as_of_date=as_of_date,
        rule_id=DecisionRuleID.D2,
        autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
        confidence=ConfidenceLevel.LOW,
        action_code="CONFIRM_OUTLIER_OBSERVATION",
        parameters=(
            ("exercise_code", exercise_code),
            ("observed_value", round(observed_value, 2)),
            ("baseline_median", round(baseline_median, 2)),
        ),
        explanation=ThreePartExplanation(
            action=f"Подтвердить или исправить запись по упражнению {exercise_code} ({observed_value:.1f} кг).",
            data_evidence=f"Значение отклоняется более чем на 4 MAD от базовой медианы ({baseline_median:.1f} кг) и помещено в карантин.",
            caveat="До подтверждения наблюдение не участвует в обновлении e1RM и тренда.",
        ),
        causal_lint_passed=True,
        algorithm_version=config.semver,
    )


def evaluate_d3_load_autoregulation(
    athlete_id: UUID,
    as_of_date: date,
    exercise_code: str,
    current_weight_kg: float,
    scheme: ProgressionScheme,
    is_lower_body: bool,
    config: AlgorithmVersionSet,
    achieved_top_of_rep_range: bool = False,
    observed_rir: float | None = None,
    target_rir: float = 2.0,
    missed_reps: int = 0,
    acute_sleep_deprivation_flag: bool = False,
    confidence: ConfidenceLevel = ConfidenceLevel.MODERATE,
) -> DecisionProposalDTO:
    """D3: Tactical next-session load autoregulation (FR-009, ALG-003, OQ-006, SC-23)."""
    max_shift = config.val("alg003.max_session_load_shift_pct")
    missed_penalty = config.val("alg003.missed_rep_penalty_pct")
    missed_cap = config.val("alg003.missed_rep_max_drop_pct")

    if missed_reps > 0:
        delta_pct = -min(missed_cap, missed_reps * missed_penalty)
        action_code = "DECREASE_LOAD_MISSED_REPS"
        evidence = f"Недовыполнено повторений: {missed_reps} (шаг -4% за повтор, потолок -{missed_cap * 100:.0f}%)."
    elif scheme == ProgressionScheme.DOUBLE_PROGRESSION:
        if achieved_top_of_rep_range:
            step = (
                config.val("alg003.dp_lower_step_pct")
                if is_lower_body
                else config.val("alg003.dp_upper_step_pct")
            )
            delta_pct = min(step, max_shift)
            action_code = "INCREASE_LOAD_DOUBLE_PROGRESSION"
            evidence = f"Достигнута верхняя граница целевого диапазона повторений в {exercise_code}."
        else:
            delta_pct = 0.0
            action_code = "HOLD_LOAD_DOUBLE_PROGRESSION"
            evidence = f"Рабочий диапазон повторений в {exercise_code} ещё осваивается."
    else:
        # RIR autoregulation
        if observed_rir is None:
            delta_pct = 0.0
            action_code = "HOLD_LOAD_NO_RIR"
            evidence = f"Отсутствует оценка RIR на ключевом подходе {exercise_code}."
        else:
            rir_diff = observed_rir - target_rir
            if abs(rir_diff) >= 1.0:
                raw_shift = rir_diff * config.val("alg003.rir_shift_step_pct")
                delta_pct = max(-max_shift, min(max_shift, raw_shift))
                action_code = (
                    "INCREASE_LOAD_RIR" if delta_pct > 0.0 else "DECREASE_LOAD_RIR"
                )
                evidence = (
                    f"Фактический RIR {observed_rir:.1f} vs целевой {target_rir:.1f} "
                    f"(сдвиг {delta_pct * 100:+.1f}%, лимит ±{max_shift * 100:.0f}%)."
                )
            else:
                delta_pct = 0.0
                action_code = "HOLD_LOAD_ON_TARGET_RIR"
                evidence = (
                    f"Фактический RIR {observed_rir:.1f} соответствует целевому {target_rir:.1f}."
                )

    next_weight = round(max(0.0, current_weight_kg * (1.0 + delta_pct)), 2)

    caveat = "Тактическая правка веса применяется автоматически с правом ручной корректировки."
    if acute_sleep_deprivation_flag:
        caveat = (
            "Зафиксирован разовый недосып (<=6 ч): субъективное усилие (RPE) на вечерней сессии "
            "может ощущаться выше обычного; ориентируйтесь на фактический RIR без форсирования."
        )

    return DecisionProposalDTO(
        proposal_id=_rule_proposal_id(
            athlete_id, as_of_date, DecisionRuleID.D3, f"{exercise_code}:{action_code}"
        ),
        athlete_id=athlete_id,
        as_of_date=as_of_date,
        rule_id=DecisionRuleID.D3,
        autonomy_level=AutonomyLevel.AUTO_TACTICAL,
        confidence=confidence,
        action_code=action_code,
        parameters=(
            ("exercise_code", exercise_code),
            ("current_weight_kg", round(current_weight_kg, 2)),
            ("next_weight_kg", next_weight),
            ("delta_pct", round(delta_pct * 100.0, 2)),
            ("acute_sleep_warning", acute_sleep_deprivation_flag),
        ),
        explanation=ThreePartExplanation(
            action=f"Установить рабочий вес в {exercise_code}: {next_weight:.2f} кг ({delta_pct * 100:+.1f}%).",
            data_evidence=evidence,
            caveat=caveat,
        ),
        causal_lint_passed=True,
        algorithm_version=config.semver,
    )


def evaluate_d4_volume_titration(
    athlete_id: UUID,
    as_of_date: date,
    muscle_group: str,
    current_weekly_sets: float,
    planned_session_sets: float,
    config: AlgorithmVersionSet,
    repeated_high_doms_sessions: int = 0,
    stagnation_without_fatigue: bool = False,
    daily_deficit_kcal: float = 0.0,
    weekly_weight_loss_pct: float = 0.0,
    confidence: ConfidenceLevel = ConfidenceLevel.MODERATE,
) -> DecisionProposalDTO | None:
    """D4: Weekly muscle volume titration & repeated DOMS >= 6/10 reduction (FR-010, BR-005, BR-006)."""
    doms_reduction_pct = config.val("alg003.doms_volume_reduction_pct")
    weekly_cap = config.val("alg001.weekly_volume_autotitration_cap")
    session_cap = config.val("alg001.session_volume_limit_sets")

    # Priority 1: Repeated DOMS >= 6/10 -> reduce weekly volume by 25%
    if repeated_high_doms_sessions >= 2:
        new_sets = round(max(2.0, current_weekly_sets * (1.0 - doms_reduction_pct)), 1)
        return DecisionProposalDTO(
            proposal_id=_rule_proposal_id(
                athlete_id, as_of_date, DecisionRuleID.D4, f"doms_drop:{muscle_group}"
            ),
            athlete_id=athlete_id,
            as_of_date=as_of_date,
            rule_id=DecisionRuleID.D4,
            autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
            confidence=confidence,
            action_code="DECREASE_VOLUME_DOMS",
            parameters=(
                ("muscle_group", muscle_group),
                ("current_weekly_sets", round(current_weekly_sets, 1)),
                ("proposed_weekly_sets", new_sets),
                ("reduction_pct", round(doms_reduction_pct * 100.0, 1)),
            ),
            explanation=ThreePartExplanation(
                action=f"Снизить недельный объём на {muscle_group} с {current_weekly_sets:.1f} до {new_sets:.1f} подходов (-{doms_reduction_pct * 100:.0f}%).",
                data_evidence=f"Повторная мышечная болезненность DOMS >= 6/10 зафиксирована в {repeated_high_doms_sessions} сессиях.",
                caveat="Снижение объёма направлено на восстановление переносимости нагрузки и требует вашего подтверждения.",
            ),
            causal_lint_passed=True,
            algorithm_version=config.semver,
        )

    if not stagnation_without_fatigue:
        return None

    # BR-006: Deficit blocks volume increase
    if is_volume_increase_blocked_by_deficit(daily_deficit_kcal, weekly_weight_loss_pct):
        return DecisionProposalDTO(
            proposal_id=_rule_proposal_id(
                athlete_id, as_of_date, DecisionRuleID.D4, f"deficit_hold:{muscle_group}"
            ),
            athlete_id=athlete_id,
            as_of_date=as_of_date,
            rule_id=DecisionRuleID.D4,
            autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
            confidence=confidence,
            action_code="HOLD_VOLUME_DEFICIT_GUARD",
            parameters=(
                ("muscle_group", muscle_group),
                ("current_weekly_sets", round(current_weekly_sets, 1)),
            ),
            explanation=ThreePartExplanation(
                action=f"Сохранить текущий объём на {muscle_group} ({current_weekly_sets:.1f} подходов/нед.) без увеличения.",
                data_evidence=f"Активен выраженный дефицит энергии ({daily_deficit_kcal:.0f} ккал/сут или {weekly_weight_loss_pct:.2f}% BW/нед).",
                caveat="В выраженном дефиците калорий повышение тренировочного объёма заблокировано для защиты восстановления.",
            ),
            causal_lint_passed=True,
            algorithm_version=config.semver,
        )

    # BR-005: Respect weekly cap (20) and session cap (11)
    if current_weekly_sets >= weekly_cap or planned_session_sets >= session_cap:
        return None

    delta = min(2.0, weekly_cap - current_weekly_sets, session_cap - planned_session_sets)
    if delta < 1.0:
        return None
    proposed = round(current_weekly_sets + delta, 1)

    return DecisionProposalDTO(
        proposal_id=_rule_proposal_id(
            athlete_id, as_of_date, DecisionRuleID.D4, f"titrate_up:{muscle_group}"
        ),
        athlete_id=athlete_id,
        as_of_date=as_of_date,
        rule_id=DecisionRuleID.D4,
        autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
        confidence=confidence,
        action_code="TITRATE_UP_VOLUME",
        parameters=(
            ("muscle_group", muscle_group),
            ("current_weekly_sets", round(current_weekly_sets, 1)),
            ("proposed_weekly_sets", proposed),
            ("delta_sets", round(delta, 1)),
        ),
        explanation=ThreePartExplanation(
            action=f"Увеличить недельный объём на {muscle_group} с {current_weekly_sets:.1f} до {proposed:.1f} подходов (+{delta:.0f}).",
            data_evidence=f"Наблюдается замедление прогресса без признаков утомления при текущем объёме ниже потолка ({weekly_cap:.0f}/нед).",
            caveat="Эффект добавления объёма будет оценён через 2–4 недели; изменение требует подтверждения.",
        ),
        causal_lint_passed=True,
        algorithm_version=config.semver,
    )


def evaluate_d7_mesocycle_adaptation(
    profile: AthleteProfile,
    as_of_date: date,
    block_week: int,
    session_adherence_14d: float,
    config: AlgorithmVersionSet,
    confidence: ConfidenceLevel = ConfidenceLevel.MODERATE,
) -> DecisionProposalDTO | None:
    """D7: 4-6 week mesocycle transition & block adaptation proposal (FR-010, DT-001)."""
    if block_week < 4:
        return None

    if session_adherence_14d < 0.70:
        action_code = "SIMPLIFY_NEXT_MESOCYCLE"
        action_text = "Упростить структуру следующего 4–6-недельного блока и снизить целевую частоту или число упражнений."
    elif profile.nutrition_goal == NutritionGoal.FAT_LOSS:
        action_code = "MAINTAIN_VOLUME_CUT_MESOCYCLE"
        action_text = "Перейти в новый 4–6-недельный блок с удержанием рабочих весов и консервативным объёмом."
    else:
        action_code = "PROGRESS_NEXT_MESOCYCLE"
        action_text = "Запланировать следующий 4–6-недельный блок с ротацией вспомогательных движений и сохранением якорных упражнений."

    return DecisionProposalDTO(
        proposal_id=_rule_proposal_id(
            profile.athlete_id, as_of_date, DecisionRuleID.D7, f"week_{block_week}"
        ),
        athlete_id=profile.athlete_id,
        as_of_date=as_of_date,
        rule_id=DecisionRuleID.D7,
        autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
        confidence=confidence,
        action_code=action_code,
        parameters=(
            ("block_week", block_week),
            ("session_adherence_14d", round(session_adherence_14d, 3)),
            ("nutrition_goal", profile.nutrition_goal.value),
        ),
        explanation=ThreePartExplanation(
            action=action_text,
            data_evidence=f"Завершена {block_week}-я неделя текущего мезоцикла; соблюдение сессий за 14 дней составляет {session_adherence_14d:.0%}.",
            caveat="Смена мезоцикла относится к стратегическим решениям и применяется только после вашего подтверждения.",
        ),
        causal_lint_passed=True,
        algorithm_version=config.semver,
    )
