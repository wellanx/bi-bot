"""M6 Multidimensional Recovery Monitor (MAA) without composite readiness scores (T-04.3).

Covers FR-013, ALG-004, BR-002, NFR-004, SC-17, SC-19, SC-22, SC-23.
Evaluates each recovery channel independently across acute (1-2d) and chronic (7d vs
[t-35:t-7]) slices with Bayesian shrinkage w_j(n) = n / (n + kappa).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from engine.domain.config import AlgorithmVersionSet
from engine.domain.math.robust_stats import (
    bayesian_shrinkage_weight,
    median_and_mad,
    modified_z_score,
)
from engine.domain.models.observations import DailyRecoverySubjectiveObs
from engine.domain.models.state import (
    ChannelZone,
    RecoveryChannelState,
    RecoveryDomainState,
)


@dataclass(frozen=True, slots=True)
class _ChannelSpec:
    name: str
    attr: str
    higher_is_worse: bool
    epsilon_key: str | None
    default_epsilon: float
    abs_red_threshold: float | None
    abs_yellow_threshold: float | None


_CHANNEL_SPECS: tuple[_ChannelSpec, ...] = (
    _ChannelSpec("sleep_hours", "sleep_hours", False, "alg004.epsilon_sleep_hours", 0.5, 5.5, 6.0),
    _ChannelSpec("sleep_quality", "sleep_quality", False, "alg004.epsilon_subjective_1_5", 0.35, 1.0, 2.0),
    _ChannelSpec("fatigue", "fatigue", True, "alg004.epsilon_subjective_1_5", 0.35, 5.0, 4.0),
    _ChannelSpec("stress", "stress", True, "alg004.epsilon_subjective_1_5", 0.35, 5.0, 4.0),
    _ChannelSpec("joint_pain", "joint_pain", True, None, 0.5, 5.0, 3.0),
    _ChannelSpec("doms", "doms", True, None, 0.5, 7.0, 6.0),
)


def _classify_channel_zone(
    spec: _ChannelSpec,
    acute_value: float | None,
    chronic_mean: float | None,
    mod_z: float | None,
    config: AlgorithmVersionSet,
) -> ChannelZone:
    if acute_value is None and chronic_mean is None:
        return ChannelZone.INSUFFICIENT_DATA

    # Absolute safety / clinical thresholds override baseline z-scores (ALG-004, SC-19, SC-22)
    ref_val = acute_value if acute_value is not None else chronic_mean
    assert ref_val is not None
    if spec.abs_red_threshold is not None:
        if spec.higher_is_worse and ref_val >= spec.abs_red_threshold:
            return ChannelZone.RED
        if not spec.higher_is_worse and (
            (spec.name == "sleep_hours" and ref_val < spec.abs_red_threshold)
            or (spec.name != "sleep_hours" and ref_val <= spec.abs_red_threshold)
        ):
            return ChannelZone.RED

    z_yellow = config.val("alg004.zone_yellow_z")
    z_red = config.val("alg004.zone_red_z")

    if mod_z is not None:
        adverse_z = mod_z if spec.higher_is_worse else -mod_z
        if adverse_z > z_red:
            return ChannelZone.RED
        if adverse_z > z_yellow:
            return ChannelZone.YELLOW

    if spec.abs_yellow_threshold is not None:
        if spec.higher_is_worse and ref_val >= spec.abs_yellow_threshold:
            return ChannelZone.YELLOW
        if not spec.higher_is_worse and ref_val <= spec.abs_yellow_threshold:
            return ChannelZone.YELLOW

    return ChannelZone.GREEN


def _evaluate_single_channel_at_date(
    spec: _ChannelSpec,
    target_date: date,
    by_date: dict[date, float],
    config: AlgorithmVersionSet,
) -> tuple[float | None, float | None, float | None, float | None, float | None, float, ChannelZone]:
    acute_vals = [
        by_date[d]
        for d in (target_date - timedelta(days=1), target_date)
        if d in by_date
    ]
    chronic_vals = [
        by_date[target_date - timedelta(days=offset)]
        for offset in range(7)
        if (target_date - timedelta(days=offset)) in by_date
    ]
    baseline_vals = [
        by_date[target_date - timedelta(days=offset)]
        for offset in range(7, 36)
        if (target_date - timedelta(days=offset)) in by_date
    ]

    acute_val = (sum(acute_vals) / len(acute_vals)) if acute_vals else None
    chronic_mean = (sum(chronic_vals) / len(chronic_vals)) if chronic_vals else None

    kappa = config.val("alg004.kappa_recovery")
    shrinkage_w = bayesian_shrinkage_weight(len(baseline_vals), kappa)

    med: float | None = None
    mad: float | None = None
    mod_z: float | None = None
    if baseline_vals:
        stats = median_and_mad(baseline_vals)
        if stats is not None:
            med, mad = stats
        if chronic_mean is not None:
            eps = config.val(spec.epsilon_key) if spec.epsilon_key else spec.default_epsilon
            mod_z = modified_z_score(chronic_mean, baseline_vals, epsilon=eps)

    zone = _classify_channel_zone(spec, acute_val, chronic_mean, mod_z, config)
    return acute_val, chronic_mean, med, mad, mod_z, shrinkage_w, zone


def evaluate_recovery_domain_state(
    as_of_date: date,
    observations: Sequence[DailyRecoverySubjectiveObs],
    config: AlgorithmVersionSet,
    max_streak_lookback_days: int = 14,
) -> RecoveryDomainState:
    """Evaluate multidimensional independent MAA recovery channels (FR-013, BR-002)."""
    # Strict causal filter (ADR-004); latest record per obs_date wins if multiple check-ins
    latest_per_day: dict[date, DailyRecoverySubjectiveObs] = {}
    for obs in observations:
        if obs.obs_date > as_of_date:
            continue
        prev = latest_per_day.get(obs.obs_date)
        if prev is None or obs.recorded_at >= prev.recorded_at:
            latest_per_day[obs.obs_date] = obs

    channel_states: list[RecoveryChannelState] = []
    for spec in _CHANNEL_SPECS:
        by_date: dict[date, float] = {}
        for d, obs in latest_per_day.items():
            raw_val = getattr(obs, spec.attr)
            if raw_val is not None:
                by_date[d] = float(raw_val)

        acute_val, chronic_mean, med, mad, mod_z, w, zone = _evaluate_single_channel_at_date(
            spec, as_of_date, by_date, config
        )

        # Count consecutive days in the current zone ending at as_of_date
        streak = 0
        if zone != ChannelZone.INSUFFICIENT_DATA:
            streak = 1
            for offset in range(1, max_streak_lookback_days):
                past_date = as_of_date - timedelta(days=offset)
                _, _, _, _, _, _, past_zone = _evaluate_single_channel_at_date(
                    spec, past_date, by_date, config
                )
                if past_zone == zone:
                    streak += 1
                else:
                    break

        channel_states.append(
            RecoveryChannelState(
                channel_name=spec.name,
                acute_value=round(acute_val, 3) if acute_val is not None else None,
                chronic_7d_mean=round(chronic_mean, 3) if chronic_mean is not None else None,
                baseline_median=round(med, 3) if med is not None else None,
                baseline_mad=round(mad, 3) if mad is not None else None,
                modified_z=round(mod_z, 3) if mod_z is not None else None,
                shrinkage_weight=round(w, 4),
                zone=zone,
                consecutive_days_in_zone=streak,
            )
        )

    # Acute sleep deprivation flag (<= 6.0 h on as_of_date, SC-23 / DT-001)
    sleep_warn_h = config.val("alg004.sleep_acute_warning_hours")
    today_obs = latest_per_day.get(as_of_date)
    acute_sleep_flag = (
        today_obs is not None
        and today_obs.sleep_hours is not None
        and today_obs.sleep_hours <= sleep_warn_h
    )

    # Joint pain alert count in last 7 days (>= 5/10, SC-22)
    pain_red = config.val("alg004.joint_pain_red_threshold")
    pain_alerts_7d = sum(
        1
        for offset in range(7)
        if (d := as_of_date - timedelta(days=offset)) in latest_per_day
        and latest_per_day[d].joint_pain is not None
        and float(latest_per_day[d].joint_pain) >= pain_red  # type: ignore[arg-type]
    )

    return RecoveryDomainState(
        as_of_date=as_of_date,
        channels=tuple(channel_states),
        acute_sleep_deprivation_flag=acute_sleep_flag,
        joint_pain_alert_count_7d=pain_alerts_7d,
    )
