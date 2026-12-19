"""Pure domain services (EP-04 + EP-09: M2, M3, M4, M6, Peaking & Taper)."""

from engine.domain.services.nutrition_engine import (
    ClampedNutritionTargets,
    NutritionEvaluationResult,
    NutritionFloors,
    compute_nutrition_floors,
    detect_water_shift_dates,
    enforce_nutrition_floors,
    estimate_lbm_boer_kg,
    evaluate_nutrition_domain_state,
)
from engine.domain.services.peaking_taper import (
    PeakingSession,
    PeakingSetPrescription,
    PeakingWeek,
    StrengthPeakingPreset,
    TaperPlan,
    TaperProfile,
    build_four_week_strength_peaking_preset,
    build_taper_plan,
    compute_kpsh_and_uoi,
)
from engine.domain.services.recovery_monitor import evaluate_recovery_domain_state
from engine.domain.services.strength_state import (
    AnchorSeriesConfig,
    evaluate_strength_domain_state,
)
from engine.domain.services.training_planner import (
    PlannedExerciseSlot,
    PlannedWorkoutDay,
    ProgressionScheme,
    WeeklyTrainingPlan,
    compute_day_fractional_volume,
    generate_deload_plan,
    generate_starting_plan,
    is_volume_increase_blocked_by_deficit,
)

__all__ = [
    "AnchorSeriesConfig",
    "ClampedNutritionTargets",
    "NutritionEvaluationResult",
    "NutritionFloors",
    "PeakingSession",
    "PeakingSetPrescription",
    "PeakingWeek",
    "PlannedExerciseSlot",
    "PlannedWorkoutDay",
    "ProgressionScheme",
    "StrengthPeakingPreset",
    "TaperPlan",
    "TaperProfile",
    "WeeklyTrainingPlan",
    "build_four_week_strength_peaking_preset",
    "build_taper_plan",
    "compute_day_fractional_volume",
    "compute_kpsh_and_uoi",
    "compute_nutrition_floors",
    "detect_water_shift_dates",
    "enforce_nutrition_floors",
    "estimate_lbm_boer_kg",
    "evaluate_nutrition_domain_state",
    "evaluate_recovery_domain_state",
    "evaluate_strength_domain_state",
    "generate_deload_plan",
    "generate_starting_plan",
    "is_volume_increase_blocked_by_deficit",
]
