"""Step/Exponential Taper (7-10d) and 4-Week Strength Peaking Preset with KPSH/UOI (T-09.4).

Covers FR-012, DT-002.
Pure domain service (ADR-001: zero I/O, zero DB/framework imports).

Metrics:
  - KPSH (КПШ, Number of Lifts): total working repetitions at >= 60% 1RM.
  - UOI  (УОИ, Average Relative Intensity): rep-weighted mean % 1RM:
        UOI = sum(sets_i * reps_i * pct_1rm_i) / sum(sets_i * reps_i)
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from engine.domain.services.training_planner import WeeklyTrainingPlan


class TaperProfile(StrEnum):
    STEP = "step"
    EXPONENTIAL = "exponential"


@dataclass(frozen=True, slots=True)
class PeakingSetPrescription:
    """Single prescribed working block for a lift in a peaking or taper session."""

    exercise_code: str
    sets: int
    reps: int
    intensity_pct_1rm: float
    target_weight_kg: float | None = None
    target_rir: float = 2.0

    @property
    def kpsh(self) -> int:
        return self.sets * self.reps


@dataclass(frozen=True, slots=True)
class PeakingSession:
    """One scheduled session inside a taper or 4-week peaking block."""

    session_date: date
    days_out: int
    label: str
    prescriptions: tuple[PeakingSetPrescription, ...]
    session_kpsh: int
    session_uoi_pct_1rm: float


@dataclass(frozen=True, slots=True)
class TaperPlan:
    """7-10 day step or exponential pre-competition taper plan (FR-012)."""

    target_meet_date: date
    start_date: date
    duration_days: int
    profile: TaperProfile
    volume_reduction_pct: float
    maintained_intensity_pct_1rm: float
    retained_frequency_ratio: float
    sessions: tuple[PeakingSession, ...]
    total_kpsh: int
    uoi_pct_1rm: float


@dataclass(frozen=True, slots=True)
class PeakingWeek:
    """One week of the 4-week strength peaking preset with KPSH and UOI aggregates."""

    week_number: int
    phase_label: str
    start_date: date
    end_date: date
    sessions: tuple[PeakingSession, ...]
    weekly_kpsh: int
    weekly_uoi_pct_1rm: float


@dataclass(frozen=True, slots=True)
class StrengthPeakingPreset:
    """Optional 4-week strength peaking mesocycle with KPSH and UOI tracking (FR-012, DT-002)."""

    target_meet_date: date
    start_date: date
    weekly_frequency: int
    weeks: tuple[PeakingWeek, ...]
    total_kpsh: int
    overall_uoi_pct_1rm: float
    taper_volume_reduction_vs_week1_pct: float


def compute_kpsh_and_uoi(
    prescriptions: Sequence[PeakingSetPrescription],
) -> tuple[int, float]:
    """Compute exact KPSH (total reps) and UOI (rep-weighted mean % 1RM)."""
    if not prescriptions:
        return 0, 0.0
    total_reps = 0
    weighted_pct_sum = 0.0
    for p in prescriptions:
        if p.sets <= 0 or p.reps <= 0:
            raise ValueError(f"sets and reps must be positive, got {p.sets}x{p.reps}")
        if not (50.0 <= p.intensity_pct_1rm <= 105.0):
            raise ValueError(
                f"intensity_pct_1rm must be in [50, 105], got {p.intensity_pct_1rm}"
            )
        nl = p.sets * p.reps
        total_reps += nl
        weighted_pct_sum += nl * p.intensity_pct_1rm
    return total_reps, round(weighted_pct_sum / total_reps, 2)


def _round_to_increment(weight_kg: float, increment_kg: float) -> float:
    if increment_kg <= 0.0:
        raise ValueError("weight_increment_kg must be positive")
    return round(round(weight_kg / increment_kg) * increment_kg, 2)


def build_taper_plan(
    base_plan: WeeklyTrainingPlan,
    target_meet_date: date,
    e1rm_by_lift: Mapping[str, float] | None = None,
    duration_days: int = 8,
    profile: TaperProfile = TaperProfile.STEP,
    volume_reduction_pct: float = 0.50,
    maintained_intensity_pct_1rm: float = 87.5,
    weight_increment_kg: float = 2.5,
) -> TaperPlan:
    """Generate a 7-10 day step or exponential taper before target_meet_date (FR-012).

    Constraints enforced:
      - duration_days in [7, 10]
      - volume_reduction_pct in [0.40, 0.60]
      - maintained_intensity_pct_1rm >= 85.0
      - retained training frequency >= 80% of base_plan
      - final 2 days before meet are rest days (no heavy loading)
    """
    if not (7 <= duration_days <= 10):
        raise ValueError(f"Taper duration_days must be in [7, 10], got {duration_days}")
    if not (0.40 <= volume_reduction_pct <= 0.60):
        raise ValueError(
            f"Taper volume_reduction_pct must be in [0.40, 0.60], got {volume_reduction_pct}"
        )
    if not (85.0 <= maintained_intensity_pct_1rm <= 95.0):
        raise ValueError(
            f"maintained_intensity_pct_1rm must be in [85.0, 95.0], got {maintained_intensity_pct_1rm}"
        )
    if not base_plan.days:
        raise ValueError("base_plan must contain at least one workout day")

    start_date = target_meet_date - timedelta(days=duration_days)
    base_count = len(base_plan.days)
    retained_count = max(1, int(math.ceil(0.80 * base_count)))
    retained_ratio = retained_count / base_count

    # Place retained sessions across [start_date .. target_meet_date - 2 days]
    usable_span = max(1, duration_days - 2)
    step_gap = usable_span / retained_count
    e1rm_map = e1rm_by_lift or {}

    sessions: list[PeakingSession] = []
    all_prescriptions: list[PeakingSetPrescription] = []

    for idx in range(retained_count):
        day = base_plan.days[idx]
        offset = int(round(idx * step_gap))
        session_date = start_date + timedelta(days=min(offset, usable_span - 1))
        days_out = (target_meet_date - session_date).days

        if profile == TaperProfile.STEP:
            keep_factor = 1.0 - volume_reduction_pct
        else:
            # Exponential decay across the taper window averaging ~(1 - volume_reduction_pct)
            frac = idx / max(1, retained_count - 1) if retained_count > 1 else 1.0
            keep_start = min(0.75, (1.0 - volume_reduction_pct) * 1.25)
            keep_end = max(0.30, (1.0 - volume_reduction_pct) * 0.70)
            keep_factor = keep_start * ((keep_end / keep_start) ** frac)

        prescriptions: list[PeakingSetPrescription] = []
        for slot in day.slots:
            taper_sets = max(1, int(round(slot.sets * keep_factor)))
            # Keep reps crisp (1-3 on anchors at >=85%, 4-6 on accessories at ~80%)
            if slot.is_anchor:
                reps = 2 if days_out >= 4 else 1
                pct = maintained_intensity_pct_1rm if days_out >= 4 else max(85.0, maintained_intensity_pct_1rm - 2.5)
                rir = 2.0
            else:
                reps = max(4, min(6, slot.rep_range_low))
                pct = 75.0
                rir = 3.0

            lift_e1rm = e1rm_map.get(slot.exercise_code)
            target_w = (
                _round_to_increment(lift_e1rm * (pct / 100.0), weight_increment_kg)
                if lift_e1rm is not None and lift_e1rm > 0.0
                else None
            )
            prescriptions.append(
                PeakingSetPrescription(
                    exercise_code=slot.exercise_code,
                    sets=taper_sets,
                    reps=reps,
                    intensity_pct_1rm=round(pct, 1),
                    target_weight_kg=target_w,
                    target_rir=rir,
                )
            )

        sess_kpsh, sess_uoi = compute_kpsh_and_uoi(prescriptions)
        all_prescriptions.extend(prescriptions)
        sessions.append(
            PeakingSession(
                session_date=session_date,
                days_out=days_out,
                label=f"{day.label} (taper -{days_out}d)",
                prescriptions=tuple(prescriptions),
                session_kpsh=sess_kpsh,
                session_uoi_pct_1rm=sess_uoi,
            )
        )

    total_kpsh, total_uoi = compute_kpsh_and_uoi(all_prescriptions)
    return TaperPlan(
        target_meet_date=target_meet_date,
        start_date=start_date,
        duration_days=duration_days,
        profile=profile,
        volume_reduction_pct=volume_reduction_pct,
        maintained_intensity_pct_1rm=maintained_intensity_pct_1rm,
        retained_frequency_ratio=round(retained_ratio, 3),
        sessions=tuple(sessions),
        total_kpsh=total_kpsh,
        uoi_pct_1rm=total_uoi,
    )


def build_four_week_strength_peaking_preset(
    e1rm_by_lift: Mapping[str, float],
    target_meet_date: date,
    weekly_frequency: int = 3,
    weight_increment_kg: float = 2.5,
) -> StrengthPeakingPreset:
    """Build optional 4-week strength peaking preset with weekly KPSH and UOI (FR-012, DT-002).

    Week 1 (days -28..-22): Transmutation  (high KPSH, UOI ~80%)
    Week 2 (days -21..-15): Intensification (medium KPSH, UOI ~84%)
    Week 3 (days -14..-8):  Realization / Openers (low KPSH, UOI ~88%)
    Week 4 (days -7..0):    Step Taper & Meet (minimal KPSH, UOI >= 85%, >=50% volume cut vs W1)
    """
    if weekly_frequency not in (3, 4):
        raise ValueError(f"weekly_frequency must be 3 or 4, got {weekly_frequency}")
    if not e1rm_by_lift:
        raise ValueError("e1rm_by_lift must contain at least one competition/anchor lift")
    for lift, val in e1rm_by_lift.items():
        if val <= 0.0:
            raise ValueError(f"e1rm for {lift!r} must be positive, got {val}")

    lifts = list(e1rm_by_lift.keys())
    start_date = target_meet_date - timedelta(days=28)

    # (week_num, phase_label, day_offsets, scheme_per_lift: list of (sets, reps, pct_1rm, rir))
    week_templates: tuple[tuple[int, str, tuple[int, ...], tuple[tuple[int, int, float, float], ...]], ...] = (
        (
            1,
            "трансмутация",
            (0, 2, 4) if weekly_frequency == 3 else (0, 1, 3, 5),
            ((4, 4, 80.0, 2.0), (3, 5, 78.0, 2.0), (4, 3, 82.5, 2.0)),
        ),
        (
            2,
            "интенсификация",
            (0, 2, 4) if weekly_frequency == 3 else (0, 1, 3, 5),
            ((4, 3, 84.0, 2.0), (3, 3, 82.5, 2.0), (3, 2, 87.0, 1.5)),
        ),
        (
            3,
            "реализация (выход на стартовые веса)",
            (0, 2, 4) if weekly_frequency == 3 else (0, 1, 3, 5),
            ((3, 2, 88.0, 1.5), (2, 2, 86.0, 2.0), (3, 1, 91.5, 1.0)),
        ),
        (
            4,
            "тейпер перед стартом",
            (0, 2, 4) if weekly_frequency == 3 else (0, 2, 4),
            ((2, 2, 85.0, 2.5), (2, 1, 87.5, 2.5), (2, 1, 85.0, 3.0)),
        ),
    )

    weeks: list[PeakingWeek] = []
    all_prescriptions: list[PeakingSetPrescription] = []

    for week_num, phase_label, offsets, schemes in week_templates:
        w_start = start_date + timedelta(days=(week_num - 1) * 7)
        w_end = w_start + timedelta(days=6)
        w_sessions: list[PeakingSession] = []
        w_prescriptions: list[PeakingSetPrescription] = []

        for s_idx, d_off in enumerate(offsets):
            s_date = w_start + timedelta(days=d_off)
            days_out = (target_meet_date - s_date).days
            sets, reps, pct, rir = schemes[s_idx % len(schemes)]

            # Distribute lifts across sessions so every lift gets trained consistently
            session_lifts = lifts if len(lifts) <= 2 else [
                lifts[(s_idx + k) % len(lifts)] for k in range(2)
            ]
            prescriptions: list[PeakingSetPrescription] = []
            for lift in session_lifts:
                target_w = _round_to_increment(
                    e1rm_by_lift[lift] * (pct / 100.0), weight_increment_kg
                )
                prescriptions.append(
                    PeakingSetPrescription(
                        exercise_code=lift,
                        sets=sets,
                        reps=reps,
                        intensity_pct_1rm=pct,
                        target_weight_kg=target_w,
                        target_rir=rir,
                    )
                )

            s_kpsh, s_uoi = compute_kpsh_and_uoi(prescriptions)
            w_prescriptions.extend(prescriptions)
            w_sessions.append(
                PeakingSession(
                    session_date=s_date,
                    days_out=days_out,
                    label=f"неделя {week_num}, сессия {s_idx + 1}",
                    prescriptions=tuple(prescriptions),
                    session_kpsh=s_kpsh,
                    session_uoi_pct_1rm=s_uoi,
                )
            )

        w_kpsh, w_uoi = compute_kpsh_and_uoi(w_prescriptions)
        all_prescriptions.extend(w_prescriptions)
        weeks.append(
            PeakingWeek(
                week_number=week_num,
                phase_label=phase_label,
                start_date=w_start,
                end_date=w_end,
                sessions=tuple(w_sessions),
                weekly_kpsh=w_kpsh,
                weekly_uoi_pct_1rm=w_uoi,
            )
        )

    total_kpsh, overall_uoi = compute_kpsh_and_uoi(all_prescriptions)
    w1_kpsh = weeks[0].weekly_kpsh
    w4_kpsh = weeks[-1].weekly_kpsh
    taper_cut_pct = round(100.0 * (w1_kpsh - w4_kpsh) / w1_kpsh, 1) if w1_kpsh > 0 else 0.0

    return StrengthPeakingPreset(
        target_meet_date=target_meet_date,
        start_date=start_date,
        weekly_frequency=weekly_frequency,
        weeks=tuple(weeks),
        total_kpsh=total_kpsh,
        overall_uoi_pct_1rm=overall_uoi,
        taper_volume_reduction_vs_week1_pct=taper_cut_pct,
    )
