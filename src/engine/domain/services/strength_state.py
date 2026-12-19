"""M2 Strength Domain State Evaluator (T-04.1).

Covers FR-007, BR-004, BR-005, ADR-004, SC-11, SC-14, SC-24.
Computes two-tier strength state (anchors vs accessories), anchor_series_epoch isolation,
weekly fractional volume, session volume limit violations, 14-day adherence, and
cardio interference conflicts.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from engine.domain.catalog import ExerciseCatalog
from engine.domain.config import AlgorithmVersionSet
from engine.domain.math.changepoints import detect_pelt_changepoints, run_lower_cusum
from engine.domain.math.e1rm import E1RMEstimate, estimate_set_e1rm, inverse_variance_smooth_e1rm
from engine.domain.math.robust_stats import modified_z_score, theil_sen_slope_ci90
from engine.domain.math.training_load import calculate_effective_weight, calculate_fractional_volume
from engine.domain.models.observations import (
    CardioModality,
    CardioSessionObs,
    DailyBodyweightObs,
    QCStatus,
    WorkoutSessionObs,
    WorkoutSetObs,
)
from engine.domain.models.state import (
    AccessoryExerciseState,
    AnchorExerciseState,
    StrengthDomainState,
)


@dataclass(frozen=True, slots=True)
class AnchorSeriesConfig:
    """Identifies an active anchor exercise and its series epoch start date (SC-14)."""

    exercise_code: str
    anchor_series_epoch: UUID
    epoch_started_on: date


def _nearest_bodyweight_on_or_before(
    target_date: date,
    bodyweights: Sequence[DailyBodyweightObs],
    fallback_weight_kg: float,
) -> float:
    """Return latest valid bodyweight with obs_date <= target_date (zero lookahead)."""
    valid = [
        bw
        for bw in bodyweights
        if bw.obs_date <= target_date and bw.qc_status not in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}
    ]
    if not valid:
        return fallback_weight_kg
    latest = max(valid, key=lambda b: (b.obs_date, b.recorded_at))
    return latest.weight_kg


def evaluate_strength_domain_state(
    as_of_date: date,
    sessions: Sequence[WorkoutSessionObs],
    bodyweights: Sequence[DailyBodyweightObs],
    cardio_sessions: Sequence[CardioSessionObs],
    anchor_configs: Sequence[AnchorSeriesConfig],
    planned_weekly_frequency: int,
    fallback_bodyweight_kg: float,
    catalog: ExerciseCatalog,
    config: AlgorithmVersionSet,
    allow_missing_rir_for_novice: bool = False,
) -> StrengthDomainState:
    """Build immutable StrengthDomainState strictly using data with obs_date <= as_of_date."""
    # Strict causal cutoff (ADR-004)
    past_sessions = sorted(
        (s for s in sessions if s.obs_date <= as_of_date),
        key=lambda s: (s.obs_date, s.recorded_at),
    )
    past_cardio = [c for c in cardio_sessions if c.obs_date <= as_of_date]

    anchor_map = {a.exercise_code: a for a in anchor_configs}
    week_start = as_of_date - timedelta(days=6)
    two_weeks_start = as_of_date - timedelta(days=13)

    # 1. Weekly fractional muscle volume & per-session volume limit check (BR-005)
    weekly_sets: list[WorkoutSetObs] = []
    session_limit = config.val("alg001.session_volume_limit_sets")
    interference_flags: list[str] = []

    for sess in past_sessions:
        if sess.obs_date >= week_start:
            weekly_sets.extend(sess.sets)
            sess_vol = calculate_fractional_volume(
                sess.sets,
                catalog=catalog,
                config=config,
                allow_missing_rir_for_novice=allow_missing_rir_for_novice,
            )
            for muscle, sets_count in sorted(sess_vol.items()):
                if sets_count > session_limit:
                    interference_flags.append(
                        f"session_volume_exceeded:{sess.obs_date.isoformat()}:{muscle}:{sets_count:.1f}"
                    )

    weekly_vol = calculate_fractional_volume(
        weekly_sets,
        catalog=catalog,
        config=config,
        allow_missing_rir_for_novice=allow_missing_rir_for_novice,
    )

    # 2. Cardio interference detection (BR-005: < 3h from lower-body strength)
    min_sep_hours = config.val("alg001.cardio_lower_separation_hours")
    for cardio in past_cardio:
        if cardio.obs_date >= week_start and cardio.hours_from_lower_body_strength is not None:
            if cardio.hours_from_lower_body_strength < min_sep_hours:
                severity = "high" if cardio.modality == CardioModality.RUNNING else "moderate"
                interference_flags.append(
                    f"cardio_lower_interference:{severity}:{cardio.obs_date.isoformat()}:{cardio.modality.value}"
                )

    # 3. 14-day adherence
    sessions_14d = sum(1 for s in past_sessions if s.obs_date >= two_weeks_start)
    expected_14d = max(1, planned_weekly_frequency * 2)
    adherence_14d = min(1.0, sessions_14d / float(expected_14d))

    # 4. Anchor exercise full probabilistic states (isolated by anchor_series_epoch)
    anchor_states: list[AnchorExerciseState] = []
    swc_pct = config.val("alg002.swc_strength_pct") * 100.0  # percent

    for anchor_cfg in anchor_configs:
        ex_def = catalog.get(anchor_cfg.exercise_code)
        if ex_def is None:
            raise KeyError(f"Unknown anchor exercise_code: {anchor_cfg.exercise_code!r}")

        # Collect per-session inverse-variance smoothed e1RM strictly inside active epoch
        session_points: list[tuple[date, E1RMEstimate]] = []
        for sess in past_sessions:
            if sess.obs_date < anchor_cfg.epoch_started_on:
                continue
            bw = _nearest_bodyweight_on_or_before(sess.obs_date, bodyweights, fallback_bodyweight_kg)
            set_estimates: list[E1RMEstimate] = []
            for s in sess.sets:
                if s.exercise_code != anchor_cfg.exercise_code:
                    continue
                w_eff = calculate_effective_weight(s.external_weight_kg, bw, ex_def.k_bw)
                est = estimate_set_e1rm(
                    effective_weight_kg=w_eff,
                    reps=s.reps,
                    rir=s.rir,
                    is_anchor=True,
                    config=config,
                    qc_status=s.qc_status,
                )
                if est is not None:
                    set_estimates.append(est)
            smoothed = inverse_variance_smooth_e1rm(set_estimates)
            if smoothed is not None:
                session_points.append((sess.obs_date, smoothed))

        sample_count = len(session_points)
        if sample_count == 0:
            anchor_states.append(
                AnchorExerciseState(
                    exercise_code=anchor_cfg.exercise_code,
                    anchor_series_epoch=anchor_cfg.anchor_series_epoch,
                    e1rm_kg=None,
                    e1rm_sigma_kg=None,
                    theil_sen_slope_pct_per_week=None,
                    theil_sen_ci90_low=None,
                    theil_sen_ci90_high=None,
                    cusum_neg=0.0,
                    pelt_changepoint_detected=False,
                    weeks_without_progress=0,
                    sample_count=0,
                )
            )
            continue

        latest_date, latest_est = session_points[-1]
        means = [pt[1].mean_kg for pt in session_points]

        # Theil-Sen over 4-6 week window (up to 42 days prior to as_of_date)
        window_start = as_of_date - timedelta(days=42)
        window_pts = [(d, e) for d, e in session_points if d >= window_start]
        slope_pct: float | None = None
        ci90_low: float | None = None
        ci90_high: float | None = None
        if len(window_pts) >= 2:
            d0 = window_pts[0][0]
            base_val = window_pts[0][1].mean_kg
            x_weeks = [(d - d0).days / 7.0 for d, _ in window_pts]
            y_pct = [((e.mean_kg - base_val) / base_val) * 100.0 for _, e in window_pts]
            ts = theil_sen_slope_ci90(x_weeks, y_pct)
            if ts is not None:
                slope_pct = ts.slope
                ci90_low = ts.ci90_low
                ci90_high = ts.ci90_high

        # Lower CUSUM on standardized residuals relative to prior baseline
        cusum_neg = 0.0
        if sample_count >= 4:
            baseline_vals = means[:-1]
            z_series: list[float] = []
            for idx in range(3, sample_count):
                prior = means[:idx]
                z = modified_z_score(means[idx], prior, epsilon=max(0.015 * means[idx], 1.0))
                if z is not None:
                    z_series.append(z)
            if z_series:
                cusum_out = run_lower_cusum(z_series, config=config)
                cusum_neg = cusum_out[-1].c_neg

        # PELT changepoint detection
        pelt_res = detect_pelt_changepoints(means, config=config, min_size=3)
        pelt_detected = len(pelt_res.changepoints) > 0

        # Weeks without progress: time since last meaningful improvement (>= SWC)
        peak_val = session_points[0][1].mean_kg
        peak_date = session_points[0][0]
        for d, est in session_points[1:]:
            if est.mean_kg >= peak_val * (1.0 + swc_pct / 100.0):
                peak_val = est.mean_kg
                peak_date = d
            elif est.mean_kg > peak_val:
                # Minor uptick below SWC does not reset long-term plateau if peak_val unchanged
                pass
        weeks_without_progress = max(0, (latest_date - peak_date).days // 7)

        anchor_states.append(
            AnchorExerciseState(
                exercise_code=anchor_cfg.exercise_code,
                anchor_series_epoch=anchor_cfg.anchor_series_epoch,
                e1rm_kg=round(latest_est.mean_kg, 2),
                e1rm_sigma_kg=round(latest_est.sigma_kg, 2),
                theil_sen_slope_pct_per_week=round(slope_pct, 4) if slope_pct is not None else None,
                theil_sen_ci90_low=round(ci90_low, 4) if ci90_low is not None else None,
                theil_sen_ci90_high=round(ci90_high, 4) if ci90_high is not None else None,
                cusum_neg=round(cusum_neg, 4),
                pelt_changepoint_detected=pelt_detected,
                weeks_without_progress=weeks_without_progress,
                sample_count=sample_count,
            )
        )

    # 5. Accessory exercises lightweight tracking
    accessory_codes: list[str] = []
    seen_acc: set[str] = set()
    for sess in past_sessions:
        for s in sess.sets:
            if s.exercise_code not in anchor_map and s.exercise_code not in seen_acc:
                seen_acc.add(s.exercise_code)
                accessory_codes.append(s.exercise_code)

    accessories: list[AccessoryExerciseState] = []
    for code in sorted(accessory_codes):
        ex_sets = [
            s
            for sess in past_sessions
            for s in sess.sets
            if s.exercise_code == code
            and s.qc_status not in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}
        ]
        last_s = ex_sets[-1] if ex_sets else None
        weekly_ex_sets = [
            s for s in weekly_sets if s.exercise_code == code
        ]
        ex_vol_map = calculate_fractional_volume(
            weekly_ex_sets,
            catalog=catalog,
            config=config,
            allow_missing_rir_for_novice=allow_missing_rir_for_novice,
        )
        max_muscle_sets = max(ex_vol_map.values()) if ex_vol_map else 0.0
        accessories.append(
            AccessoryExerciseState(
                exercise_code=code,
                last_working_weight_kg=last_s.external_weight_kg if last_s else None,
                last_reps=last_s.reps if last_s else None,
                last_rir=last_s.rir if last_s else None,
                weekly_fractional_sets=max_muscle_sets,
            )
        )

    return StrengthDomainState(
        as_of_date=as_of_date,
        anchors=tuple(anchor_states),
        accessories=tuple(accessories),
        weekly_muscle_volume=tuple(sorted(weekly_vol.items())),
        session_adherence_14d=round(adherence_14d, 4),
        cardio_interference_flags=tuple(interference_flags),
    )
