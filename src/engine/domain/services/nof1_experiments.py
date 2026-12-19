"""Master of 3-4 Week Single-Factor N-of-1 Micro-Experiments and Verification (T-10.2).

Covers FR-016, FR-017, BR-001, BR-010, DT-003.
Pure domain service (ADR-001: zero I/O, zero DB/framework imports).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from statistics import median
from uuid import UUID

from engine.domain.models.state import (
    NutritionOperationalMode,
    TrainingOperationalMode,
)

SQRT_2 = math.sqrt(2.0)


class Nof1DesignType(StrEnum):
    AB = "ab"
    ABA = "aba"


class Nof1PhaseLabel(StrEnum):
    BASELINE_A = "baseline_a"
    WASHOUT = "washout"
    INTERVENTION_B = "intervention_b"
    RETURN_BASELINE_A = "return_baseline_a"


class Nof1Verdict(StrEnum):
    SUPPORTED = "supported"
    INCONCLUSIVE = "inconclusive"
    NOT_SUPPORTED = "not_supported"


@dataclass(frozen=True, slots=True)
class Nof1PhaseWindow:
    phase: Nof1PhaseLabel
    start_date: date
    end_date: date

    @property
    def duration_days(self) -> int:
        return (self.end_date - self.start_date).days + 1


@dataclass(frozen=True, slots=True)
class Nof1ExperimentProtocol:
    """Single-factor 21-28 day N-of-1 micro-experiment specification (FR-016)."""

    experiment_id: UUID
    athlete_id: UUID
    factor_name: str
    baseline_protocol: str
    intervention_protocol: str
    outcome_metric: str
    expected_direction: int  # +1 (higher is better) or -1 (lower is better)
    swc_threshold: float
    design: Nof1DesignType
    start_date: date
    end_date: date
    washout_days: int
    held_constant_factors: tuple[str, ...]
    phases: tuple[Nof1PhaseWindow, ...]
    min_completeness: float = 0.80
    min_adherence: float = 0.80

    @property
    def total_days(self) -> int:
        return (self.end_date - self.start_date).days + 1


@dataclass(frozen=True, slots=True)
class Nof1DailyObservation:
    """One daily observation recorded during an active N-of-1 micro-experiment."""

    obs_date: date
    outcome_value: float | None
    adhered_to_protocol: bool
    confounder_note: str | None = None


@dataclass(frozen=True, slots=True)
class Nof1VerificationResult:
    """Post-experiment verification outcome with 3-part Russian explanation (FR-016, FR-017)."""

    experiment_id: UUID
    verdict: Nof1Verdict
    baseline_n: int
    intervention_n: int
    completeness: float
    adherence_rate: float
    baseline_mean: float | None
    intervention_mean: float | None
    baseline_median: float | None
    intervention_median: float | None
    mean_diff_b_minus_a: float | None
    directed_effect: float | None
    p_value: float | None
    exceeds_swc: bool
    confounders_detected: tuple[str, ...]
    action_text: str
    evidence_text: str
    caveat_text: str


def design_nof1_microexperiment(
    experiment_id: UUID,
    athlete_id: UUID,
    factor_name: str,
    baseline_protocol: str,
    intervention_protocol: str,
    outcome_metric: str,
    expected_direction: int,
    swc_threshold: float,
    start_date: date,
    duration_days: int = 28,
    design: Nof1DesignType = Nof1DesignType.AB,
    washout_days: int = 2,
    held_constant_factors: Sequence[str] = (),
    training_mode: TrainingOperationalMode = TrainingOperationalMode.ACTIVE_ADAPTIVE,
    nutrition_mode: NutritionOperationalMode = NutritionOperationalMode.ACTIVE_ADAPTIVE,
) -> Nof1ExperimentProtocol:
    """Create a validated 3-4 week (21-28d) single-factor N-of-1 micro-experiment (FR-016).

    Enforces BR-001 safety veto before allowing any self-experimentation.
    """
    if training_mode in (
        TrainingOperationalMode.SAFETY_RESTRICTED,
        TrainingOperationalMode.ABSTENTION,
    ) or nutrition_mode in (
        NutritionOperationalMode.REDS_PAUSE_STABILIZATION,
        NutritionOperationalMode.HARD_ABSTENTION,
    ):
        raise ValueError(
            "N-of-1 micro-experiments are blocked while safety restriction or abstention is active (BR-001)"
        )

    if not factor_name.strip() or not outcome_metric.strip():
        raise ValueError("factor_name and outcome_metric must be non-empty")
    if expected_direction not in (-1, 1):
        raise ValueError("expected_direction must be +1 or -1")
    if swc_threshold <= 0.0 or not math.isfinite(swc_threshold):
        raise ValueError("swc_threshold must be positive and finite")
    if not (21 <= duration_days <= 28):
        raise ValueError(f"duration_days must be in [21, 28] (3-4 weeks), got {duration_days}")
    if not (0 <= washout_days <= 3):
        raise ValueError(f"washout_days must be in [0, 3], got {washout_days}")

    end_date = start_date + timedelta(days=duration_days - 1)
    phases: list[Nof1PhaseWindow] = []

    if design == Nof1DesignType.AB:
        active_days = duration_days - washout_days
        a_days = active_days // 2
        b_days = active_days - a_days

        a_start = start_date
        a_end = a_start + timedelta(days=a_days - 1)
        phases.append(Nof1PhaseWindow(Nof1PhaseLabel.BASELINE_A, a_start, a_end))

        cursor = a_end + timedelta(days=1)
        if washout_days > 0:
            w_end = cursor + timedelta(days=washout_days - 1)
            phases.append(Nof1PhaseWindow(Nof1PhaseLabel.WASHOUT, cursor, w_end))
            cursor = w_end + timedelta(days=1)

        b_end = cursor + timedelta(days=b_days - 1)
        phases.append(Nof1PhaseWindow(Nof1PhaseLabel.INTERVENTION_B, cursor, b_end))
    else:
        # ABA crossover with optional washout between A->B and B->A
        total_washout = 2 * washout_days
        active_days = duration_days - total_washout
        a1_days = active_days // 3
        b_days = active_days // 3 + (active_days % 3)
        a2_days = active_days - a1_days - b_days

        cursor = start_date
        a1_end = cursor + timedelta(days=a1_days - 1)
        phases.append(Nof1PhaseWindow(Nof1PhaseLabel.BASELINE_A, cursor, a1_end))
        cursor = a1_end + timedelta(days=1)

        if washout_days > 0:
            w1_end = cursor + timedelta(days=washout_days - 1)
            phases.append(Nof1PhaseWindow(Nof1PhaseLabel.WASHOUT, cursor, w1_end))
            cursor = w1_end + timedelta(days=1)

        b_end = cursor + timedelta(days=b_days - 1)
        phases.append(Nof1PhaseWindow(Nof1PhaseLabel.INTERVENTION_B, cursor, b_end))
        cursor = b_end + timedelta(days=1)

        if washout_days > 0:
            w2_end = cursor + timedelta(days=washout_days - 1)
            phases.append(Nof1PhaseWindow(Nof1PhaseLabel.WASHOUT, cursor, w2_end))
            cursor = w2_end + timedelta(days=1)

        a2_end = cursor + timedelta(days=a2_days - 1)
        phases.append(Nof1PhaseWindow(Nof1PhaseLabel.RETURN_BASELINE_A, cursor, a2_end))

    return Nof1ExperimentProtocol(
        experiment_id=experiment_id,
        athlete_id=athlete_id,
        factor_name=factor_name.strip(),
        baseline_protocol=baseline_protocol.strip(),
        intervention_protocol=intervention_protocol.strip(),
        outcome_metric=outcome_metric.strip(),
        expected_direction=expected_direction,
        swc_threshold=swc_threshold,
        design=design,
        start_date=start_date,
        end_date=end_date,
        washout_days=washout_days,
        held_constant_factors=tuple(f.strip() for f in held_constant_factors if f.strip()),
        phases=tuple(phases),
    )


def _phase_for_date(protocol: Nof1ExperimentProtocol, d: date) -> Nof1PhaseLabel | None:
    for window in protocol.phases:
        if window.start_date <= d <= window.end_date:
            return window.phase
    return None


def _sample_variance(vals: Sequence[float], mean_val: float) -> float:
    if len(vals) < 2:
        return 0.0
    return sum((v - mean_val) ** 2 for v in vals) / (len(vals) - 1)


def evaluate_nof1_experiment(
    protocol: Nof1ExperimentProtocol,
    observations: Sequence[Nof1DailyObservation],
    alpha: float = 0.05,
) -> Nof1VerificationResult:
    """Verify a completed single-factor N-of-1 micro-experiment (FR-016, FR-017)."""
    a_vals: list[float] = []
    b_vals: list[float] = []
    confounders: list[str] = []

    non_washout_expected = sum(
        w.duration_days for w in protocol.phases if w.phase != Nof1PhaseLabel.WASHOUT
    )
    adhered_days = 0
    logged_non_washout = 0

    for obs in observations:
        phase = _phase_for_date(protocol, obs.obs_date)
        if phase is None or phase == Nof1PhaseLabel.WASHOUT:
            continue
        logged_non_washout += 1
        if obs.adhered_to_protocol:
            adhered_days += 1
        if obs.confounder_note and obs.confounder_note.strip():
            confounders.append(f"{obs.obs_date.isoformat()}: {obs.confounder_note.strip()}")
        if obs.outcome_value is None or not math.isfinite(obs.outcome_value):
            continue
        if phase in (Nof1PhaseLabel.BASELINE_A, Nof1PhaseLabel.RETURN_BASELINE_A):
            a_vals.append(obs.outcome_value)
        elif phase == Nof1PhaseLabel.INTERVENTION_B:
            b_vals.append(obs.outcome_value)

    n_a = len(a_vals)
    n_b = len(b_vals)
    completeness = ((n_a + n_b) / non_washout_expected) if non_washout_expected > 0 else 0.0
    adherence = (adhered_days / logged_non_washout) if logged_non_washout > 0 else 0.0

    if n_a < 4 or n_b < 4:
        return Nof1VerificationResult(
            experiment_id=protocol.experiment_id,
            verdict=Nof1Verdict.INCONCLUSIVE,
            baseline_n=n_a,
            intervention_n=n_b,
            completeness=round(completeness, 4),
            adherence_rate=round(adherence, 4),
            baseline_mean=None,
            intervention_mean=None,
            baseline_median=None,
            intervention_median=None,
            mean_diff_b_minus_a=None,
            directed_effect=None,
            p_value=None,
            exceeds_swc=False,
            confounders_detected=tuple(confounders),
            action_text="не фиксировать изменение протокола — недостаточно данных для вывода",
            evidence_text=(
                f"в эксперименте «{protocol.factor_name}» собрано {n_a} наблюдений в фазе a "
                f"и {n_b} в фазе b (полнота {100.0 * completeness:.0f}%)"
            ),
            caveat_text="для корректной оценки требуется минимум по 4 наблюдения в каждой фазе и полнота от 80%",
        )

    mean_a = sum(a_vals) / n_a
    mean_b = sum(b_vals) / n_b
    med_a = float(median(a_vals))
    med_b = float(median(b_vals))
    diff = mean_b - mean_a
    directed = diff * protocol.expected_direction

    var_a = _sample_variance(a_vals, mean_a)
    var_b = _sample_variance(b_vals, mean_b)
    se = math.sqrt(max((var_a / n_a) + (var_b / n_b), 1e-12))
    z_stat = diff / se
    p_val = min(1.0, max(0.0, math.erfc(abs(z_stat) / SQRT_2)))
    exceeds_swc = directed >= protocol.swc_threshold

    quality_blocked = (
        completeness < protocol.min_completeness
        or adherence < protocol.min_adherence
        or len(confounders) > 0
    )

    if quality_blocked:
        verdict = Nof1Verdict.INCONCLUSIVE
        reasons: list[str] = []
        if completeness < protocol.min_completeness:
            reasons.append(f"полнота {100.0 * completeness:.0f}% < {100.0 * protocol.min_completeness:.0f}%")
        if adherence < protocol.min_adherence:
            reasons.append(f"соблюдение {100.0 * adherence:.0f}% < {100.0 * protocol.min_adherence:.0f}%")
        if confounders:
            reasons.append(f"зафиксированы смешивающие факторы ({len(confounders)})")
        action_text = "повторить микроэксперимент в более стабильном периоде без фиксации изменений"
        evidence_text = (
            f"сдвиг «{protocol.outcome_metric}» составил {diff:+.3f} "
            f"(фаза a: {mean_a:.2f}, фаза b: {mean_b:.2f}, p={p_val:.3f}), "
            f"но качество протокола нарушено: {', '.join(reasons)}"
        )
        caveat_text = "результат признан неопределённым из-за неполноты данных, низкого соблюдения или внешних помех"
    elif exceeds_swc and p_val <= alpha:
        verdict = Nof1Verdict.SUPPORTED
        action_text = f"можно закрепить протокол «{protocol.intervention_protocol}» в личном плане"
        evidence_text = (
            f"в контролируемом {protocol.total_days}-дневном эксперименте ({protocol.design.value}) "
            f"показатель «{protocol.outcome_metric}» изменился на {diff:+.3f} "
            f"(фаза a: {mean_a:.2f} -> фаза b: {mean_b:.2f}, swc={protocol.swc_threshold:.3f}, p={p_val:.4f})"
        )
        caveat_text = "вывод относится только к текущему блоку и контексту; при смене режима нагрузки требуется повторная проверка"
    else:
        verdict = Nof1Verdict.NOT_SUPPORTED
        action_text = f"оставить базовый протокол «{protocol.baseline_protocol}»"
        evidence_text = (
            f"сдвиг «{protocol.outcome_metric}» составил {diff:+.3f} "
            f"(фаза a: {mean_a:.2f}, фаза b: {mean_b:.2f}, swc={protocol.swc_threshold:.3f}, p={p_val:.3f}), "
            f"что не подтверждает практически значимое улучшение"
        )
        caveat_text = "отсутствие эффекта в 3–4-недельном окне не исключает малый эффект ниже порога swc"

    return Nof1VerificationResult(
        experiment_id=protocol.experiment_id,
        verdict=verdict,
        baseline_n=n_a,
        intervention_n=n_b,
        completeness=round(completeness, 4),
        adherence_rate=round(adherence, 4),
        baseline_mean=round(mean_a, 4),
        intervention_mean=round(mean_b, 4),
        baseline_median=round(med_a, 4),
        intervention_median=round(med_b, 4),
        mean_diff_b_minus_a=round(diff, 4),
        directed_effect=round(directed, 4),
        p_value=round(p_val, 6),
        exceeds_swc=exceeds_swc,
        confounders_detected=tuple(confounders),
        action_text=action_text,
        evidence_text=evidence_text,
        caveat_text=caveat_text,
    )
