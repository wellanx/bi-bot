"""Pure domain weekly training program generator (ADR-001, DEC-09).

Builds an editable, evidence-aligned weekly split from AthleteProfile and the
canonical ExerciseCatalog without side effects or I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.domain.catalog import ExerciseCatalog
from engine.domain.models.observations import AthleteProfile, TrainingGoal


@dataclass(frozen=True, slots=True)
class ProgramExercise:
    exercise_code: str
    exercise_name: str
    sets: int
    reps: str
    rir: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "exercise_code": self.exercise_code,
            "exercise_name": self.exercise_name,
            "sets": self.sets,
            "reps": self.reps,
            "rir": self.rir,
        }


@dataclass(frozen=True, slots=True)
class ProgramDay:
    day_index: int
    title: str
    exercises: tuple[ProgramExercise, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "day_index": self.day_index,
            "title": self.title,
            "exercises": [ex.to_dict() for ex in self.exercises],
        }


@dataclass(frozen=True, slots=True)
class TrainingProgram:
    title: str
    split_type: str
    days: tuple[ProgramDay, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "split_type": self.split_type,
            "days": [d.to_dict() for d in self.days],
        }


_GOAL_TITLES: dict[TrainingGoal, str] = {
    TrainingGoal.HYPERTROPHY: "гипертрофия",
    TrainingGoal.STRENGTH: "сила",
    TrainingGoal.POWERBUILDING: "пауэрбилдинг",
    TrainingGoal.STREETLIFTING: "стритлифтинг",
}


def _prescription(goal: TrainingGoal, is_anchor: bool, is_novice: bool) -> tuple[int, str, float]:
    """Return (sets, reps_range, target_rir) by goal, anchor status, and experience."""
    if goal == TrainingGoal.STRENGTH:
        sets, reps, rir = (4, "3-5", 2.0) if is_anchor else (3, "6-8", 2.0)
    elif goal == TrainingGoal.STREETLIFTING:
        sets, reps, rir = (4, "4-6", 2.0) if is_anchor else (3, "8-10", 2.0)
    elif goal == TrainingGoal.POWERBUILDING:
        sets, reps, rir = (4, "5-6", 2.0) if is_anchor else (3, "8-12", 1.5)
    else:  # HYPERTROPHY
        sets, reps, rir = (3, "6-10", 2.0) if is_anchor else (3, "10-15", 1.5)

    if is_novice and sets > 2:
        sets -= 1
    return sets, reps, rir


def _split_templates(goal: TrainingGoal, freq: int) -> tuple[str, list[tuple[str, list[str]]]]:
    """Select split structure and exercise codes tailored to goal and weekly frequency."""
    if goal == TrainingGoal.STREETLIFTING:
        if freq <= 2:
            return (
                "full_body_2",
                [
                    ("день 1 · база А", ["weighted_pull_up", "weighted_dip", "barbell_back_squat", "seated_cable_row", "incline_dumbbell_curl"]),
                    ("день 2 · база Б", ["weighted_chin_up", "overhead_barbell_press", "romanian_deadlift", "barbell_bent_over_row", "overhead_triceps_extension"]),
                ],
            )
        if freq == 3:
            return (
                "full_body_3",
                [
                    ("день 1 · тяжёлый верх и ноги", ["weighted_pull_up", "weighted_dip", "barbell_back_squat", "dumbbell_lateral_raise"]),
                    ("день 2 · жим и задняя цепь", ["barbell_bench_press", "romanian_deadlift", "weighted_chin_up", "overhead_triceps_extension"]),
                    ("день 3 · объёмный стритлифтинг", ["weighted_dip", "weighted_pull_up", "barbell_front_squat", "seated_cable_row", "incline_dumbbell_curl"]),
                ],
            )
        if freq == 4:
            return (
                "upper_lower_4",
                [
                    ("день 1 · верх А (стритлифтинг)", ["weighted_pull_up", "weighted_dip", "barbell_bent_over_row", "dumbbell_lateral_raise", "incline_dumbbell_curl"]),
                    ("день 2 · низ А", ["barbell_back_squat", "romanian_deadlift", "leg_extension", "standing_calf_raise"]),
                    ("день 3 · верх Б (силовой)", ["weighted_chin_up", "barbell_bench_press", "overhead_barbell_press", "seated_cable_row", "overhead_triceps_extension"]),
                    ("день 4 · низ Б", ["conventional_deadlift", "barbell_front_squat", "seated_leg_curl", "standing_calf_raise"]),
                ],
            )
        return (
            "upper_lower_ppl_5",
            [
                ("день 1 · верх А", ["weighted_pull_up", "weighted_dip", "seated_cable_row", "dumbbell_lateral_raise"]),
                ("день 2 · низ А", ["barbell_back_squat", "romanian_deadlift", "leg_extension", "standing_calf_raise"]),
                ("день 3 · тяга", ["weighted_chin_up", "barbell_bent_over_row", "seated_cable_row", "incline_dumbbell_curl"]),
                ("день 4 · жим", ["weighted_dip", "barbell_bench_press", "overhead_barbell_press", "overhead_triceps_extension"]),
                ("день 5 · ноги", ["conventional_deadlift", "leg_press", "seated_leg_curl", "standing_calf_raise"]),
            ],
        )

    if goal == TrainingGoal.STRENGTH:
        if freq <= 2:
            return (
                "full_body_2",
                [
                    ("день 1 · присед и жим", ["barbell_back_squat", "barbell_bench_press", "barbell_bent_over_row", "romanian_deadlift", "dumbbell_lateral_raise"]),
                    ("день 2 · тяга и верх", ["conventional_deadlift", "overhead_barbell_press", "weighted_pull_up", "barbell_front_squat", "overhead_triceps_extension"]),
                ],
            )
        if freq == 3:
            return (
                "full_body_3",
                [
                    ("день 1 · присед + жим", ["barbell_back_squat", "barbell_bench_press", "barbell_bent_over_row", "incline_dumbbell_curl"]),
                    ("день 2 · становая + жим стоя", ["conventional_deadlift", "overhead_barbell_press", "weighted_pull_up", "seated_leg_curl"]),
                    ("день 3 · присед + наклонный жим", ["barbell_front_squat", "incline_dumbbell_press", "seated_cable_row", "romanian_deadlift"]),
                ],
            )
        if freq == 4:
            return (
                "upper_lower_4",
                [
                    ("день 1 · низ А (присед)", ["barbell_back_squat", "romanian_deadlift", "leg_press", "standing_calf_raise"]),
                    ("день 2 · верх А (жим)", ["barbell_bench_press", "barbell_bent_over_row", "overhead_barbell_press", "overhead_triceps_extension"]),
                    ("день 3 · низ Б (тяга)", ["conventional_deadlift", "barbell_front_squat", "seated_leg_curl", "leg_extension"]),
                    ("день 4 · верх Б (подсобка)", ["incline_dumbbell_press", "weighted_pull_up", "seated_cable_row", "dumbbell_lateral_raise", "incline_dumbbell_curl"]),
                ],
            )
        return (
            "strength_5",
            [
                ("день 1 · тяжёлый присед", ["barbell_back_squat", "leg_press", "seated_leg_curl", "standing_calf_raise"]),
                ("день 2 · тяжёлый жим", ["barbell_bench_press", "overhead_barbell_press", "weighted_dip", "overhead_triceps_extension"]),
                ("день 3 · спина и тяга", ["barbell_bent_over_row", "weighted_pull_up", "seated_cable_row", "incline_dumbbell_curl"]),
                ("день 4 · тяжёлая становая", ["conventional_deadlift", "barbell_front_squat", "leg_extension", "standing_calf_raise"]),
                ("день 5 · жимовая подсобка", ["incline_dumbbell_press", "barbell_bench_press", "dumbbell_lateral_raise", "overhead_triceps_extension"]),
            ],
        )

    # HYPERTROPHY & POWERBUILDING
    if freq <= 2:
        return (
            "full_body_2",
            [
                ("день 1 · фулбоди А", ["barbell_back_squat", "barbell_bench_press", "barbell_bent_over_row", "seated_leg_curl", "dumbbell_lateral_raise"]),
                ("день 2 · фулбоди Б", ["romanian_deadlift", "incline_dumbbell_press", "weighted_pull_up", "leg_press", "incline_dumbbell_curl", "overhead_triceps_extension"]),
            ],
        )
    if freq == 3:
        return (
            "full_body_3",
            [
                ("день 1 · фулбоди А", ["barbell_back_squat", "barbell_bench_press", "seated_cable_row", "dumbbell_lateral_raise", "incline_dumbbell_curl"]),
                ("день 2 · фулбоди Б", ["romanian_deadlift", "overhead_barbell_press", "weighted_pull_up", "leg_extension", "overhead_triceps_extension"]),
                ("день 3 · фулбоди В", ["leg_press", "incline_dumbbell_press", "barbell_bent_over_row", "seated_leg_curl", "standing_calf_raise"]),
            ],
        )
    if freq == 4:
        return (
            "upper_lower_4",
            [
                ("день 1 · верх А", ["barbell_bench_press", "barbell_bent_over_row", "overhead_barbell_press", "seated_cable_row", "overhead_triceps_extension"]),
                ("день 2 · низ А", ["barbell_back_squat", "romanian_deadlift", "leg_extension", "seated_leg_curl", "standing_calf_raise"]),
                ("день 3 · верх Б", ["incline_dumbbell_press", "weighted_pull_up", "weighted_dip", "dumbbell_lateral_raise", "incline_dumbbell_curl"]),
                ("день 4 · низ Б", ["conventional_deadlift" if goal == TrainingGoal.POWERBUILDING else "leg_press", "barbell_front_squat", "seated_leg_curl", "leg_extension", "standing_calf_raise"]),
            ],
        )
    return (
        "upper_lower_ppl_5",
        [
            ("день 1 · верх А", ["barbell_bench_press", "barbell_bent_over_row", "incline_dumbbell_press", "dumbbell_lateral_raise"]),
            ("день 2 · низ А", ["barbell_back_squat", "romanian_deadlift", "leg_extension", "standing_calf_raise"]),
            ("день 3 · тяга", ["weighted_pull_up", "seated_cable_row", "barbell_bent_over_row", "incline_dumbbell_curl"]),
            ("день 4 · жим", ["overhead_barbell_press", "incline_dumbbell_press", "weighted_dip", "overhead_triceps_extension"]),
            ("день 5 · ноги", ["leg_press", "seated_leg_curl", "leg_extension", "standing_calf_raise"]),
        ],
    )


def generate_training_program(
    profile: AthleteProfile,
    catalog: ExerciseCatalog,
) -> TrainingProgram:
    """Generate a structured weekly training program from profile and canonical catalog."""
    freq = max(2, min(5, int(profile.weekly_frequency)))
    is_novice = profile.training_experience_months < 6
    split_type, day_specs = _split_templates(profile.training_goal, freq)

    days: list[ProgramDay] = []
    for idx, (day_title, codes) in enumerate(day_specs, start=1):
        exercises: list[ProgramExercise] = []
        for code in codes:
            ex_def = catalog.get(code)
            if ex_def is None:
                continue
            sets, reps, rir = _prescription(profile.training_goal, ex_def.is_anchor_eligible, is_novice)
            exercises.append(
                ProgramExercise(
                    exercise_code=ex_def.code,
                    exercise_name=ex_def.display_name_ru.lower(),
                    sets=sets,
                    reps=reps,
                    rir=rir,
                )
            )
        days.append(ProgramDay(day_index=idx, title=day_title, exercises=tuple(exercises)))

    goal_label = _GOAL_TITLES.get(profile.training_goal, "силовые тренировки")
    title = f"программа · {goal_label} · {freq} дн/нед"
    return TrainingProgram(title=title, split_type=split_type, days=tuple(days))
