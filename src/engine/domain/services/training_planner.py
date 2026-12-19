"""M3 Training Plan Generator, Deload Builder, and Deficit Adaptation (T-04.2).

Covers FR-008, FR-010, BR-005, BR-006, BR-007, DEC-04, SC-01.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum

from engine.domain.catalog import ExerciseCatalog
from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.observations import (
    AthleteProfile,
    ExperienceStratum,
    TrainingGoal,
    derive_profile_metrics,
)


class ProgressionScheme(StrEnum):
    DOUBLE_PROGRESSION = "double_progression"
    DUP_RIR_AUTOREGULATED = "dup_rir_autoregulated"


@dataclass(frozen=True, slots=True)
class PlannedExerciseSlot:
    exercise_code: str
    sets: int
    rep_range_low: int
    rep_range_high: int
    target_rir: float
    is_anchor: bool


@dataclass(frozen=True, slots=True)
class PlannedWorkoutDay:
    day_index: int
    label: str
    slots: tuple[PlannedExerciseSlot, ...]


@dataclass(frozen=True, slots=True)
class WeeklyTrainingPlan:
    progression_scheme: ProgressionScheme
    rir_optional_weeks: int
    days: tuple[PlannedWorkoutDay, ...]
    anchor_codes: tuple[str, ...]
    is_deload: bool = False
    deload_duration_days: int | None = None
    volume_reduction_pct: float = 0.0


def compute_day_fractional_volume(
    day: PlannedWorkoutDay,
    catalog: ExerciseCatalog,
) -> dict[str, float]:
    """Compute fractional sets per muscle in a single planned session (BR-005)."""
    vol: dict[str, float] = {}
    for slot in day.slots:
        ex = catalog.get(slot.exercise_code)
        if ex is None:
            raise KeyError(f"Unknown exercise_code in plan: {slot.exercise_code!r}")
        for muscle, alpha in ex.muscle_weights:
            vol[muscle] = round(vol.get(muscle, 0.0) + slot.sets * alpha, 4)
    return vol


def generate_starting_plan(
    profile: AthleteProfile,
    catalog: ExerciseCatalog,
    config: AlgorithmVersionSet,
) -> WeeklyTrainingPlan:
    """Generate starting weekly split obeying FR-008 and BR-005 constraints."""
    metrics = derive_profile_metrics(profile)
    is_novice = metrics.experience_stratum == ExperienceStratum.NOVICE
    scheme = (
        ProgressionScheme.DOUBLE_PROGRESSION
        if is_novice
        else ProgressionScheme.DUP_RIR_AUTOREGULATED
    )
    rir_opt_weeks = 3 if is_novice else 0

    freq = profile.weekly_frequency
    is_street = profile.training_goal == TrainingGoal.STREETLIFTING
    is_hyp = profile.training_goal in {TrainingGoal.HYPERTROPHY, TrainingGoal.POWERBUILDING}
    is_str = profile.training_goal == TrainingGoal.STRENGTH

    upper_push = "weighted_dip" if is_street else "barbell_bench_press"
    upper_pull = "weighted_pull_up" if is_street else "barbell_bent_over_row"
    lower_quad = "barbell_back_squat"
    lower_hinge = "conventional_deadlift" if is_str else "romanian_deadlift"
    anchors = (lower_quad, lower_hinge, upper_push, upper_pull)

    main_rep_low, main_rep_high = (3, 6) if is_str else ((5, 8) if is_street else (6, 10))
    main_sets = 3 if is_novice else 4

    def _full_body_a(idx: int) -> PlannedWorkoutDay:
        slots = [
            PlannedExerciseSlot(lower_quad, main_sets, main_rep_low, main_rep_high, 2.0, True),
            PlannedExerciseSlot(upper_push, main_sets, main_rep_low, main_rep_high, 2.0, True),
            PlannedExerciseSlot(upper_pull, 3, 6, 10, 2.0, True),
        ]
        if is_hyp:
            slots.extend(
                [
                    PlannedExerciseSlot("seated_leg_curl", 2, 10, 15, 1.5, False),
                    PlannedExerciseSlot("overhead_triceps_extension", 2, 10, 15, 1.5, False),
                    PlannedExerciseSlot("standing_calf_raise", 2, 10, 15, 1.5, False),
                ]
            )
        return PlannedWorkoutDay(idx, "Full Body A", tuple(slots))

    def _full_body_b(idx: int) -> PlannedWorkoutDay:
        slots = [
            PlannedExerciseSlot(lower_hinge, main_sets, main_rep_low, main_rep_high, 2.0, True),
            PlannedExerciseSlot("overhead_barbell_press", 3, 6, 10, 2.0, False),
            PlannedExerciseSlot("weighted_pull_up" if not is_street else "seated_cable_row", 3, 6, 10, 2.0, False),
        ]
        if is_hyp:
            slots.extend(
                [
                    PlannedExerciseSlot("leg_extension", 2, 10, 15, 1.5, False),
                    PlannedExerciseSlot("incline_dumbbell_curl", 2, 10, 15, 1.5, False),
                    PlannedExerciseSlot("dumbbell_lateral_raise", 2, 12, 15, 1.5, False),
                ]
            )
        return PlannedWorkoutDay(idx, "Full Body B", tuple(slots))

    def _upper_day(idx: int, label: str, heavy: bool) -> PlannedWorkoutDay:
        r_low, r_high = (4, 6) if heavy and not is_novice else (8, 12)
        slots = [
            PlannedExerciseSlot(upper_push, main_sets, r_low, r_high, 2.0, True),
            PlannedExerciseSlot(upper_pull, main_sets, r_low, r_high, 2.0, True),
            PlannedExerciseSlot("incline_dumbbell_press", 2, 8, 12, 2.0, False),
            PlannedExerciseSlot("seated_cable_row", 2, 8, 12, 2.0, False),
        ]
        if is_hyp:
            slots.extend(
                [
                    PlannedExerciseSlot("overhead_triceps_extension", 2, 10, 15, 1.5, False),
                    PlannedExerciseSlot("incline_dumbbell_curl", 2, 10, 15, 1.5, False),
                    PlannedExerciseSlot("dumbbell_lateral_raise", 2, 12, 15, 1.5, False),
                ]
            )
        return PlannedWorkoutDay(idx, label, tuple(slots))

    def _lower_day(idx: int, label: str, heavy: bool) -> PlannedWorkoutDay:
        r_low, r_high = (4, 6) if heavy and not is_novice else (8, 12)
        slots = [
            PlannedExerciseSlot(lower_quad, main_sets, r_low, r_high, 2.0, True),
            PlannedExerciseSlot(lower_hinge, 3, r_low, r_high, 2.0, True),
        ]
        if is_hyp:
            slots.extend(
                [
                    PlannedExerciseSlot("leg_extension", 2, 10, 15, 1.5, False),
                    PlannedExerciseSlot("seated_leg_curl", 2, 10, 15, 1.5, False),
                    PlannedExerciseSlot("standing_calf_raise", 3, 10, 15, 1.5, False),
                ]
            )
        return PlannedWorkoutDay(idx, label, tuple(slots))

    if freq == 2:
        days = (_full_body_a(1), _full_body_b(2))
    elif freq == 3:
        days = (_full_body_a(1), _full_body_b(2), _full_body_a(3))
    elif freq == 4:
        days = (
            _upper_day(1, "Upper Heavy", heavy=True),
            _lower_day(2, "Lower Heavy", heavy=True),
            _upper_day(3, "Upper Volume", heavy=False),
            _lower_day(4, "Lower Volume", heavy=False),
        )
    else:  # freq == 5
        days = (
            _upper_day(1, "Upper Heavy", heavy=True),
            _lower_day(2, "Lower Heavy", heavy=True),
            _upper_day(3, "Upper Volume", heavy=False),
            _lower_day(4, "Lower Volume", heavy=False),
            _full_body_b(5),
        )

    # Enforce BR-005 per-session volume cap <= 11 fractional sets
    session_limit = config.val("alg001.session_volume_limit_sets")
    for day in days:
        vol = compute_day_fractional_volume(day, catalog)
        for muscle, sets_count in vol.items():
            if sets_count > session_limit:
                raise ValueError(
                    f"Generated plan violates BR-005 session limit ({sets_count} > {session_limit}) "
                    f"for muscle {muscle!r} on {day.label!r}"
                )

    return WeeklyTrainingPlan(
        progression_scheme=scheme,
        rir_optional_weeks=rir_opt_weeks,
        days=days,
        anchor_codes=anchors,
    )


def generate_deload_plan(
    base_plan: WeeklyTrainingPlan,
    volume_reduction_pct: float = 0.45,
    duration_days: int = 6,
    target_rir_shift: float = 2.0,
) -> WeeklyTrainingPlan:
    """Create a 5-7 day reactive deload reducing volume 40-50% while keeping core lifts (BR-007)."""
    if not (5 <= duration_days <= 7):
        raise ValueError(f"Deload duration_days must be in [5, 7], got {duration_days}")
    if not (0.40 <= volume_reduction_pct <= 0.50):
        raise ValueError(
            f"Deload volume_reduction_pct must be in [0.40, 0.50], got {volume_reduction_pct}"
        )

    keep_ratio = 1.0 - volume_reduction_pct
    deload_days: list[PlannedWorkoutDay] = []
    for day in base_plan.days:
        new_slots: list[PlannedExerciseSlot] = []
        for slot in day.slots:
            reduced_sets = max(1, int(math.floor(slot.sets * keep_ratio + 0.5)))
            new_slots.append(
                PlannedExerciseSlot(
                    exercise_code=slot.exercise_code,
                    sets=reduced_sets,
                    rep_range_low=slot.rep_range_low,
                    rep_range_high=slot.rep_range_high,
                    target_rir=min(5.0, slot.target_rir + target_rir_shift),
                    is_anchor=slot.is_anchor,
                )
            )
        deload_days.append(
            PlannedWorkoutDay(
                day_index=day.day_index,
                label=f"{day.label} (Deload)",
                slots=tuple(new_slots),
            )
        )

    return WeeklyTrainingPlan(
        progression_scheme=base_plan.progression_scheme,
        rir_optional_weeks=base_plan.rir_optional_weeks,
        days=tuple(deload_days),
        anchor_codes=base_plan.anchor_codes,
        is_deload=True,
        deload_duration_days=duration_days,
        volume_reduction_pct=volume_reduction_pct,
    )


def is_volume_increase_blocked_by_deficit(
    daily_deficit_kcal: float,
    weekly_bw_loss_pct: float,
) -> bool:
    """Return True if volume growth must be blocked due to aggressive deficit (BR-006)."""
    return daily_deficit_kcal > 500.0 or weekly_bw_loss_pct > 0.5
