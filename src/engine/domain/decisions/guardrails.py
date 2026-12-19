"""Guardrails (D9) and coupled operational mode finite-state machines (T-05.1).

Covers FR-015, BR-001, BR-006, BR-009, ADR-005, AC-002, SC-03, SC-04, SC-08, SC-20, SC-21, SC-22.
Priority #1 deterministic safety barrier: overrides all progression and nutrition rules.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from uuid import NAMESPACE_URL, UUID, uuid5

from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.observations import (
    AthleteProfile,
    REDsScreeningObs,
    derive_profile_metrics,
)
from engine.domain.models.state import (
    AthleteOperationalModesState,
    AutonomyLevel,
    ConfidenceLevel,
    DataQualityState,
    DecisionProposalDTO,
    DecisionRuleID,
    EnergyBalanceState,
    NutritionOperationalMode,
    PersonalizationPhase,
    RecoveryDomainState,
    SafetyDomainState,
    ThreePartExplanation,
    TrainingOperationalMode,
)


def _deterministic_proposal_id(athlete_id: UUID, as_of_date: date, action_code: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"{athlete_id}:{as_of_date.isoformat()}:D9:{action_code}")


@dataclass(frozen=True, slots=True)
class GuardrailEvaluationResult:
    """Output of the Priority #1 Guardrails (D9) evaluation."""

    safety_state: SafetyDomainState
    operational_modes: AthleteOperationalModesState
    veto_proposals: tuple[DecisionProposalDTO, ...]
    calibration_return_active: bool
    deload_required_by_pain: bool


def determine_personalization_phase(
    days_tracked: int,
    completed_sessions: int,
    completeness_28d: float,
    days_since_last_workout: int | None,
) -> tuple[PersonalizationPhase, bool]:
    """Compute personalization phase (BR-009) and post-pause calibration flag (SC-08, AQ-005)."""
    if days_tracked < 14 or completed_sessions < 4:
        return PersonalizationPhase.PHASE_0_COLD_START, False
    if days_since_last_workout is not None and days_since_last_workout > 21:
        return PersonalizationPhase.PHASE_1_CALIBRATION, True
    if days_tracked < 42:
        return PersonalizationPhase.PHASE_1_CALIBRATION, False
    if days_tracked >= 60 and completeness_28d >= 0.80:
        return PersonalizationPhase.PHASE_3_NOF1, False
    return PersonalizationPhase.PHASE_2_ADAPTIVE, False


def evaluate_guardrails_and_modes(
    profile: AthleteProfile,
    as_of_date: date,
    recovery: RecoveryDomainState,
    energy_balance: EnergyBalanceState | None,
    data_quality: DataQualityState,
    config: AlgorithmVersionSet,
    days_tracked: int,
    completed_sessions: int,
    latest_reds_screening: REDsScreeningObs | None = None,
    nutrition_tracking_enabled: bool = True,
    deload_or_taper_active: bool = False,
) -> GuardrailEvaluationResult:
    """Evaluate Priority #1 Guardrails (D9) and coupled training/nutrition FSM modes (BR-001)."""
    metrics = derive_profile_metrics(profile)
    min_age = config.intval("br001.min_age_years")
    min_bmi = config.val("br001.min_bmi")
    min_completeness = config.val("br001.min_completeness_14d")
    reds_flags_min = config.intval("br001.reds_pause_flags_min")

    hard_triggers: list[str] = []
    if profile.age_years < min_age:
        hard_triggers.append("age_below_18")
    if metrics.bmi < min_bmi:
        hard_triggers.append("bmi_below_18_5")
    if profile.is_pregnant:
        hard_triggers.append("pregnancy_contraindication")
    ed_flag = profile.has_eating_disorder_history or (
        latest_reds_screening is not None and latest_reds_screening.eating_disorder_risk_flag
    )
    if ed_flag:
        hard_triggers.append("eating_disorder_risk")

    reds_flags_count = (
        latest_reds_screening.positive_flags_count if latest_reds_screening is not None else 0
    )
    scale_contradiction = (
        energy_balance.scale_contradiction_flag if energy_balance is not None else False
    )
    reds_pause = reds_flags_count >= reds_flags_min

    safety_restricted_triggers: list[str] = []
    if recovery.joint_pain_alert_count_7d >= 1:
        safety_restricted_triggers.append("acute_joint_pain_ge_5")
    if profile.medical_contraindications:
        safety_restricted_triggers.append("medical_contraindications_present")
    if reds_pause:
        safety_restricted_triggers.append("reds_cluster_active")

    deload_by_pain = recovery.joint_pain_alert_count_7d >= 2

    safety_state = SafetyDomainState(
        as_of_date=as_of_date,
        hard_abstention_triggers=tuple(hard_triggers),
        reds_flags_count=reds_flags_count,
        reds_pause_active=reds_pause,
        safety_restricted_triggers=tuple(safety_restricted_triggers),
        eating_disorder_flag=ed_flag,
    )

    phase, calibration_return = determine_personalization_phase(
        days_tracked=days_tracked,
        completed_sessions=completed_sessions,
        completeness_28d=data_quality.completeness_28d,
        days_since_last_workout=data_quality.days_since_last_workout,
    )

    vetos: list[DecisionProposalDTO] = []
    veto_reasons: list[str] = []

    # 1. Hard Abstention (SC-20) — highest priority
    if hard_triggers:
        veto_reasons.extend(hard_triggers)
        training_mode = TrainingOperationalMode.ABSTENTION
        nutrition_mode = NutritionOperationalMode.HARD_ABSTENTION
        vetos.append(
            DecisionProposalDTO(
                proposal_id=_deterministic_proposal_id(
                    profile.athlete_id, as_of_date, "hard_abstention"
                ),
                athlete_id=profile.athlete_id,
                as_of_date=as_of_date,
                rule_id=DecisionRuleID.D9,
                autonomy_level=AutonomyLevel.HARD_SAFETY_VETO,
                confidence=ConfidenceLevel.HIGH,
                action_code="HARD_ABSTENTION",
                parameters=(("triggers", ",".join(hard_triggers)),),
                explanation=ThreePartExplanation(
                    action="Приостановить автоматические рекомендации по питанию и прогрессии нагрузок и обратиться к профильному врачу.",
                    data_evidence=f"Зафиксированы критерии безусловного воздержания (BR-001): {', '.join(hard_triggers)}.",
                    caveat="Система не является медицинским изделием и не формирует программы при наличии этих факторов риска.",
                ),
                causal_lint_passed=True,
                algorithm_version=config.semver,
                is_veto=True,
            )
        )
    # 2. REDs Pause Stabilization (SC-21)
    elif reds_pause:
        veto_reasons.append("reds_pause_stabilization")
        training_mode = TrainingOperationalMode.SAFETY_RESTRICTED
        nutrition_mode = (
            NutritionOperationalMode.REDS_PAUSE_STABILIZATION
            if nutrition_tracking_enabled
            else NutritionOperationalMode.DISABLED
        )
        vetos.append(
            DecisionProposalDTO(
                proposal_id=_deterministic_proposal_id(
                    profile.athlete_id, as_of_date, "reds_pause_stabilization"
                ),
                athlete_id=profile.athlete_id,
                as_of_date=as_of_date,
                rule_id=DecisionRuleID.D9,
                autonomy_level=AutonomyLevel.HARD_SAFETY_VETO,
                confidence=ConfidenceLevel.HIGH,
                action_code="REDS_PAUSE_STABILIZATION",
                parameters=(("reds_flags_count", reds_flags_count),),
                explanation=ThreePartExplanation(
                    action="Заблокировать дефицит калорий и рост тренировочного объёма; перейти в режим стабилизации и пройти очную оценку REDs.",
                    data_evidence=f"Обнаружено {reds_flags_count} положительных индикаторов кластера REDs (порог >= {reds_flags_min}).",
                    caveat="Стабилизация энергии и очная консультация спортивного врача имеют безусловный приоритет над тренировочными целями.",
                ),
                causal_lint_passed=True,
                algorithm_version=config.semver,
                is_veto=True,
            )
        )
    else:
        # 3. Determine base training and nutrition modes from phase, completeness, pain, deload
        insufficient_data = (
            phase != PersonalizationPhase.PHASE_0_COLD_START
            and data_quality.completeness_14d < min_completeness
        )

        if safety_restricted_triggers:
            veto_reasons.extend(safety_restricted_triggers)
            training_mode = TrainingOperationalMode.SAFETY_RESTRICTED
            vetos.append(
                DecisionProposalDTO(
                    proposal_id=_deterministic_proposal_id(
                        profile.athlete_id, as_of_date, "safety_restricted"
                    ),
                    athlete_id=profile.athlete_id,
                    as_of_date=as_of_date,
                    rule_id=DecisionRuleID.D9,
                    autonomy_level=AutonomyLevel.HARD_SAFETY_VETO,
                    confidence=ConfidenceLevel.HIGH,
                    action_code="SAFETY_RESTRICTED",
                    parameters=(
                        ("triggers", ",".join(safety_restricted_triggers)),
                        ("deload_recommended", deload_by_pain),
                    ),
                    explanation=ThreePartExplanation(
                        action="Заблокировать повышение рабочего веса и объёма в затронутых паттернах"
                        + (" и запланировать разгрузочную неделю (deload)." if deload_by_pain else "."),
                        data_evidence=f"Сигналы ограничения безопасности: {', '.join(safety_restricted_triggers)} (эпизодов боли за 7 дн.: {recovery.joint_pain_alert_count_7d}).",
                        caveat="При сохранении или усилении суставной боли рекомендуется очный осмотр специалиста.",
                    ),
                    causal_lint_passed=True,
                    algorithm_version=config.semver,
                    is_veto=True,
                )
            )
        elif insufficient_data:
            veto_reasons.append("completeness_below_50_pct")
            training_mode = TrainingOperationalMode.ABSTENTION
            vetos.append(
                DecisionProposalDTO(
                    proposal_id=_deterministic_proposal_id(
                        profile.athlete_id, as_of_date, "data_abstention"
                    ),
                    athlete_id=profile.athlete_id,
                    as_of_date=as_of_date,
                    rule_id=DecisionRuleID.D9,
                    autonomy_level=AutonomyLevel.HARD_SAFETY_VETO,
                    confidence=ConfidenceLevel.LOW,
                    action_code="DATA_COMPLETENESS_ABSTENTION",
                    parameters=(("completeness_14d", round(data_quality.completeness_14d, 3)),),
                    explanation=ThreePartExplanation(
                        action="Воздержаться от автоматических изменений плана до восстановления регулярного ввода данных.",
                        data_evidence=f"Полнота данных за последние 14 дней составляет {data_quality.completeness_14d:.0%} (порог >= {min_completeness:.0%}).",
                        caveat="Недостаток наблюдений повышает риск ошибочной коррекции; пропуски не интерполируются.",
                    ),
                    causal_lint_passed=True,
                    algorithm_version=config.semver,
                    is_veto=True,
                )
            )
        elif phase == PersonalizationPhase.PHASE_0_COLD_START or calibration_return:
            training_mode = TrainingOperationalMode.COLD_START
        elif deload_or_taper_active:
            training_mode = TrainingOperationalMode.DELOAD_OR_TAPER
        else:
            training_mode = TrainingOperationalMode.ACTIVE_ADAPTIVE

        # Nutrition FSM coupled with completeness, cold start, and scale contradiction
        if not nutrition_tracking_enabled:
            nutrition_mode = NutritionOperationalMode.DISABLED
        elif insufficient_data or phase == PersonalizationPhase.PHASE_0_COLD_START:
            nutrition_mode = NutritionOperationalMode.COLD_START
        else:
            nutrition_mode = NutritionOperationalMode.ACTIVE_ADAPTIVE

        if scale_contradiction and nutrition_tracking_enabled:
            veto_reasons.append("scale_contradiction_freeze")
            vetos.append(
                DecisionProposalDTO(
                    proposal_id=_deterministic_proposal_id(
                        profile.athlete_id, as_of_date, "scale_contradiction_freeze"
                    ),
                    athlete_id=profile.athlete_id,
                    as_of_date=as_of_date,
                    rule_id=DecisionRuleID.D9,
                    autonomy_level=AutonomyLevel.HARD_SAFETY_VETO,
                    confidence=ConfidenceLevel.LOW,
                    action_code="FREEZE_NUTRITION_CONTRADICTION",
                    parameters=(("scale_contradiction_flag", True),),
                    explanation=ThreePartExplanation(
                        action="Заморозить автокоррекции калорийности, проверить учёт питания и пройти скрининг REDs.",
                        data_evidence="Наблюдается выраженное снижение массы тела на фоне задекларированного профицита калорий.",
                        caveat="Противоречие между дневником и весами не позволяет безопасно пересчитывать целевую калорийность.",
                    ),
                    causal_lint_passed=True,
                    algorithm_version=config.semver,
                    is_veto=True,
                )
            )

    modes = AthleteOperationalModesState(
        as_of_date=as_of_date,
        training_mode=training_mode,
        nutrition_mode=nutrition_mode,
        phase=phase,
        active_veto_reasons=tuple(veto_reasons),
    )

    return GuardrailEvaluationResult(
        safety_state=safety_state,
        operational_modes=modes,
        veto_proposals=tuple(vetos),
        calibration_return_active=calibration_return,
        deload_required_by_pain=deload_by_pain,
    )


_PROGRESSION_ACTION_PREFIXES = ("INCREASE_", "PROGRESS_", "TITRATE_UP")
_CALORIE_CUT_ACTION_PREFIXES = ("DECREASE_CALORIES", "CUT_CALORIES")


def apply_guardrail_vetos(
    candidate_proposals: Sequence[DecisionProposalDTO],
    guardrail_result: GuardrailEvaluationResult,
) -> tuple[DecisionProposalDTO, ...]:
    """Enforce BR-001: D9 vetos strictly override conflicting progression or nutrition proposals."""
    modes = guardrail_result.operational_modes
    filtered: list[DecisionProposalDTO] = list(guardrail_result.veto_proposals)

    for prop in candidate_proposals:
        if prop.rule_id == DecisionRuleID.D9:
            filtered.append(prop)
            continue

        # Hard abstention or data abstention blocks all non-D9 adaptive proposals
        if (
            modes.nutrition_mode == NutritionOperationalMode.HARD_ABSTENTION
            or modes.training_mode == TrainingOperationalMode.ABSTENTION
        ):
            continue

        # REDs pause blocks any calorie cut and any load/volume progression
        if modes.nutrition_mode == NutritionOperationalMode.REDS_PAUSE_STABILIZATION:
            if prop.rule_id == DecisionRuleID.D8 or prop.action_code.startswith(
                _PROGRESSION_ACTION_PREFIXES + _CALORIE_CUT_ACTION_PREFIXES
            ):
                continue

        # Safety restricted blocks load/volume increases
        if modes.training_mode == TrainingOperationalMode.SAFETY_RESTRICTED:
            if prop.action_code.startswith(_PROGRESSION_ACTION_PREFIXES):
                continue

        # Scale contradiction freezes D8 nutrition adjustments
        if (
            "scale_contradiction_freeze" in modes.active_veto_reasons
            and prop.rule_id == DecisionRuleID.D8
        ):
            continue

        filtered.append(prop)

    return tuple(filtered)
