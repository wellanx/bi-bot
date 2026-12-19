"""Plateau detector D5 (3 branches) and reactive deload D6 (T-05.3).

Covers FR-011, DT-002, BR-005, BR-006, BR-007, SC-08, SC-17, SC-18, SC-22, SC-25.
Pure domain module: deterministic, zero DB/IO/clock dependencies.
"""

from __future__ import annotations

from datetime import date
from uuid import NAMESPACE_URL, UUID, uuid5

from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.observations import AthleteProfile
from engine.domain.models.state import (
    AnchorExerciseState,
    AutonomyLevel,
    ChannelZone,
    ConfidenceLevel,
    DecisionProposalDTO,
    DecisionRuleID,
    RecoveryDomainState,
    StrengthDomainState,
    ThreePartExplanation,
)
from engine.domain.services.training_planner import is_volume_increase_blocked_by_deficit


def _proposal_id(athlete_id: UUID, as_of_date: date, rule_id: DecisionRuleID, tag: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"{athlete_id}:{as_of_date.isoformat()}:{rule_id.value}:{tag}")


def evaluate_d6_reactive_deload(
    athlete_id: UUID,
    as_of_date: date,
    strength: StrengthDomainState,
    recovery: RecoveryDomainState,
    config: AlgorithmVersionSet,
    calibration_return_active: bool = False,
    confidence: ConfidenceLevel = ConfidenceLevel.MODERATE,
) -> DecisionProposalDTO | None:
    """D6: Daily reactive deload trigger evaluation (FR-011, DT-002, BR-007, SC-17, SC-18, SC-22).

    Triggers when any of the following holds (unless calibration return after >21d pause):
    1. Lower CUSUM > h_c (3.5) on >= 2 anchor exercises.
    2. >= 2 independent recovery channels in RED zone for >= 5 consecutive days.
       (An isolated single HRV drop with normal subjective channels does NOT trigger — SC-18.)
    3. Joint pain >= 5/10 recorded >= 2 times in 7 days (SC-22).
    """
    if calibration_return_active:
        return None

    cusum_h = config.val("alg005.cusum_h")
    cusum_anchors = [a.exercise_code for a in strength.anchors if a.cusum_neg > cusum_h]
    persistent_red_channels = [
        ch.channel_name
        for ch in recovery.channels
        if ch.zone == ChannelZone.RED and ch.consecutive_days_in_zone >= 5
    ]

    triggers: list[str] = []
    if len(cusum_anchors) >= 2:
        triggers.append(f"cusum_drop_anchors:{','.join(cusum_anchors)}")
    if len(persistent_red_channels) >= 2:
        triggers.append(f"red_recovery_channels_5d:{','.join(persistent_red_channels)}")
    if recovery.joint_pain_alert_count_7d >= 2:
        triggers.append(f"repeated_joint_pain_7d:{recovery.joint_pain_alert_count_7d}")

    if not triggers:
        return None

    return DecisionProposalDTO(
        proposal_id=_proposal_id(athlete_id, as_of_date, DecisionRuleID.D6, "reactive_deload"),
        athlete_id=athlete_id,
        as_of_date=as_of_date,
        rule_id=DecisionRuleID.D6,
        autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
        confidence=confidence,
        action_code="PROPOSE_REACTIVE_DELOAD",
        parameters=(
            ("duration_days", 6),
            ("volume_reduction_pct", 45.0),
            ("keep_anchors", True),
            ("block_volume_increase", True),
            ("triggers", ";".join(triggers)),
        ),
        explanation=ThreePartExplanation(
            action="Провести реактивную разгрузочную неделю (deload) на 5–7 дней со снижением объёма на 40–50% и сохранением базовых движений.",
            data_evidence=f"Сработали критерии реактивной разгрузки D6: {', '.join(triggers)}.",
            caveat="Полная отмена тренировок не требуется; переход в разгрузочную неделю применяется после вашего подтверждения.",
        ),
        causal_lint_passed=True,
        algorithm_version=config.semver,
    )


def evaluate_d5_plateau_detector(
    profile: AthleteProfile,
    as_of_date: date,
    anchor: AnchorExerciseState,
    muscle_group: str,
    weekly_muscle_volume: float,
    planned_session_sets: float,
    recovery: RecoveryDomainState,
    session_adherence_14d: float,
    days_since_last_workout: int | None,
    config: AlgorithmVersionSet,
    daily_deficit_kcal: float = 0.0,
    weekly_weight_loss_pct: float = 0.0,
    confidence: ConfidenceLevel = ConfidenceLevel.MODERATE,
) -> DecisionProposalDTO | None:
    """D5: Weekly 3-branch plateau detector (FR-011, DT-002, SC-08, SC-25).

    Branches:
    1. Fatigue signs present -> deload branch.
    2. V_{m,w} < 16 sets/wk, session sets < limit, and no deficit block -> add volume branch.
    3. Otherwise (high volume / session cap reached / deficit) -> exercise/rep-range rotation (SC-25).
    """
    # SC-08: Do not declare false plateau during a training pause or poor adherence
    if (days_since_last_workout is not None and days_since_last_workout >= 7) or (
        session_adherence_14d < 0.50
    ):
        return None

    min_weeks = 6 if profile.training_experience_months > 36 else 4
    if anchor.weeks_without_progress < min_weeks:
        return None
    if (
        anchor.theil_sen_slope_pct_per_week is not None
        and anchor.theil_sen_slope_pct_per_week > 0.25
    ):
        return None

    # Branch 1: Fatigue present -> Deload
    has_fatigue_signal = anchor.cusum_neg > 2.5 or any(
        ch.zone == ChannelZone.RED and ch.consecutive_days_in_zone >= 3
        for ch in recovery.channels
    )
    if has_fatigue_signal:
        return DecisionProposalDTO(
            proposal_id=_proposal_id(
                profile.athlete_id, as_of_date, DecisionRuleID.D5, f"deload:{anchor.exercise_code}"
            ),
            athlete_id=profile.athlete_id,
            as_of_date=as_of_date,
            rule_id=DecisionRuleID.D5,
            autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
            confidence=confidence,
            action_code="PLATEAU_BRANCH_DELOAD",
            parameters=(
                ("exercise_code", anchor.exercise_code),
                ("weeks_without_progress", anchor.weeks_without_progress),
                ("branch", "deload"),
            ),
            explanation=ThreePartExplanation(
                action=f"Провести разгрузочную неделю (5–7 дн., объём -40–50%) перед возобновлением прогрессии в {anchor.exercise_code}.",
                data_evidence=f"Зафиксировано {anchor.weeks_without_progress} нед. без роста e1RM в {anchor.exercise_code} на фоне сигналов накопленного утомления.",
                caveat="Сначала необходимо снять утомление, прежде чем добавлять объём или менять упражнение.",
            ),
            causal_lint_passed=True,
            algorithm_version=config.semver,
        )

    session_cap = config.val("alg001.session_volume_limit_sets")
    weekly_cap = config.val("alg001.weekly_volume_autotitration_cap")
    deficit_blocked = is_volume_increase_blocked_by_deficit(
        daily_deficit_kcal=daily_deficit_kcal,
        weekly_bw_loss_pct=weekly_weight_loss_pct,
    )

    # Branch 2: Low-to-moderate volume (< 16 sets/wk), below session cap, no deficit block -> Add volume
    if weekly_muscle_volume < 16.0 and planned_session_sets < session_cap and not deficit_blocked:
        delta = min(2.0, weekly_cap - weekly_muscle_volume, session_cap - planned_session_sets)
        if delta >= 1.0:
            proposed_sets = round(weekly_muscle_volume + delta, 1)
            return DecisionProposalDTO(
                proposal_id=_proposal_id(
                    profile.athlete_id,
                    as_of_date,
                    DecisionRuleID.D5,
                    f"volume:{anchor.exercise_code}",
                ),
                athlete_id=profile.athlete_id,
                as_of_date=as_of_date,
                rule_id=DecisionRuleID.D5,
                autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
                confidence=confidence,
                action_code="PLATEAU_BRANCH_ADD_VOLUME",
                parameters=(
                    ("exercise_code", anchor.exercise_code),
                    ("muscle_group", muscle_group),
                    ("current_weekly_sets", round(weekly_muscle_volume, 1)),
                    ("proposed_weekly_sets", proposed_sets),
                    ("branch", "add_volume"),
                ),
                explanation=ThreePartExplanation(
                    action=f"Добавить +{delta:.0f} подхода/нед. на {muscle_group} (до {proposed_sets:.1f}/нед.) для преодоления плато в {anchor.exercise_code}.",
                    data_evidence=f"Отсутствие роста e1RM в {anchor.exercise_code} в течение {anchor.weeks_without_progress} нед. при умеренном объёме ({weekly_muscle_volume:.1f} < 16) и без признаков утомления.",
                    caveat="Эффект добавления объёма проверяется через 2–4 недели; изменение требует подтверждения.",
                ),
                causal_lint_passed=True,
                algorithm_version=config.semver,
            )

    # Branch 3: High volume (>= 16) or session cap reached or deficit -> Rotation without raising volume (SC-25)
    return DecisionProposalDTO(
        proposal_id=_proposal_id(
            profile.athlete_id, as_of_date, DecisionRuleID.D5, f"rotation:{anchor.exercise_code}"
        ),
        athlete_id=profile.athlete_id,
        as_of_date=as_of_date,
        rule_id=DecisionRuleID.D5,
        autonomy_level=AutonomyLevel.REQUIRES_CONFIRMATION,
        confidence=confidence,
        action_code="PLATEAU_BRANCH_ROTATION",
        parameters=(
            ("exercise_code", anchor.exercise_code),
            ("muscle_group", muscle_group),
            ("current_weekly_sets", round(weekly_muscle_volume, 1)),
            ("planned_session_sets", round(planned_session_sets, 1)),
            ("volume_cap_respected", True),
            ("branch", "rotation"),
        ),
        explanation=ThreePartExplanation(
            action=f"Выполнить ротацию вариации движения или диапазона повторений для {anchor.exercise_code} без увеличения объёма.",
            data_evidence=f"Плато в {anchor.exercise_code} ({anchor.weeks_without_progress} нед.) при высоком объёме ({weekly_muscle_volume:.1f}/нед., {planned_session_sets:.1f}/сессию) или активном ограничении дефицита.",
            caveat="Дальнейший рост объёма выше верхнего предела нецелесообразен; смена вариации поможет сдвинуть прогресс.",
        ),
        causal_lint_passed=True,
        algorithm_version=config.semver,
    )
