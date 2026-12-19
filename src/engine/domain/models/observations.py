"""Immutable domain DTOs for athlete profile, data epochs, and raw observations (T-02.1).

Covers FR-001 through FR-005, BR-002, BR-003, ADR-001, ADR-004, ADR-006.
Strictly excludes forbidden metrics (BR-002): readiness score, Banister FFM,
ACWR, tracker calories, wrist PPG HR in strength training, sleep stages, and BIA.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import TypeVar
from uuid import UUID

T = TypeVar("T")


def _require_tz_aware(dt: datetime, field_name: str) -> None:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


def _require_finite(value: float, field_name: str) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{field_name} must be finite, got {value!r}")


class BiologicalSex(StrEnum):
    MALE = "male"
    FEMALE = "female"


class ExperienceStratum(StrEnum):
    NOVICE = "novice"  # < 12 months
    TRAINED = "trained"  # >= 12 months


class TrainingGoal(StrEnum):
    STRENGTH = "strength"
    HYPERTROPHY = "hypertrophy"
    POWERBUILDING = "powerbuilding"
    STREETLIFTING = "streetlifting"


class NutritionGoal(StrEnum):
    FAT_LOSS = "fat_loss"
    MAINTENANCE_RECOMP = "maintenance_recomp"
    MUSCLE_GAIN = "muscle_gain"


class NutritionMode(StrEnum):
    BASIC = "basic"  # kcal + protein only; fat floor & carb R0 adjustment disabled
    FULL = "full"  # kcal + protein + fats + carbs


class QCStatus(StrEnum):
    VALID = "valid"
    QUARANTINED_OUTLIER = "quarantined_outlier"
    CONFIRMED_OUTLIER = "confirmed_outlier"
    REJECTED = "rejected"


class CardioModality(StrEnum):
    RUNNING = "running"
    CYCLING = "cycling"
    ROWING = "rowing"
    WALKING = "walking"
    OTHER = "other"


class ContextEventType(StrEnum):
    CREATINE_START = "creatine_start"
    MENSTRUATION_START = "menstruation_start"
    ILLNESS = "illness"
    FLIGHT_TRAVEL = "flight_travel"
    TRACKER_CHANGE = "tracker_change"
    NUTRITION_MODE_CHANGE = "nutrition_mode_change"
    TRAINING_PAUSE_START = "training_pause_start"
    TRAINING_PAUSE_END = "training_pause_end"


class DataSourceEpochDomain(StrEnum):
    WEARABLE = "wearable"
    NUTRITION_TRACKING = "nutrition_tracking"


@dataclass(frozen=True, slots=True)
class AthleteProfile:
    """Athlete profile snapshot (FR-001, DEC-01, DEC-02, DEC-05)."""

    athlete_id: UUID
    age_years: int
    sex: BiologicalSex
    height_cm: float
    weight_kg: float
    training_experience_months: int
    training_goal: TrainingGoal
    nutrition_goal: NutritionGoal
    nutrition_mode: NutritionMode
    weekly_frequency: int
    recorded_at: datetime
    timezone: str = "UTC"
    equipment: frozenset[str] = field(default_factory=frozenset)
    is_elite: bool = False
    competitive_profile: bool = False
    target_meet_date: date | None = None
    is_pregnant: bool = False
    has_eating_disorder_history: bool = False
    medical_contraindications: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        _require_finite(self.height_cm, "height_cm")
        _require_finite(self.weight_kg, "weight_kg")
        if not (1 <= self.age_years <= 120):
            raise ValueError(f"age_years must be in [1, 120], got {self.age_years}")
        if not (100.0 <= self.height_cm <= 250.0):
            raise ValueError(f"height_cm must be in [100, 250], got {self.height_cm}")
        if not (25.0 <= self.weight_kg <= 300.0):
            raise ValueError(f"weight_kg must be in [25, 300], got {self.weight_kg}")
        if self.training_experience_months < 0:
            raise ValueError("training_experience_months must be >= 0")
        if not (2 <= self.weekly_frequency <= 5):
            raise ValueError(f"weekly_frequency must be in [2, 5], got {self.weekly_frequency}")
        if not self.timezone.strip():
            raise ValueError("timezone must be non-empty")


@dataclass(frozen=True, slots=True)
class ProfileMetrics:
    """Derived baseline profile metrics and stratification (FR-001, DEC-01)."""

    rmr_kcal: float
    bmi: float
    experience_stratum: ExperienceStratum
    reduced_precision_flags: tuple[str, ...]


def calculate_rmr_mifflin_st_jeor(
    weight_kg: float, height_cm: float, age_years: int, sex: BiologicalSex
) -> float:
    """Calculate resting metabolic rate via Mifflin-St Jeor equation (FR-001)."""
    _require_finite(weight_kg, "weight_kg")
    _require_finite(height_cm, "height_cm")
    if weight_kg <= 0.0 or height_cm <= 0.0 or age_years <= 0:
        raise ValueError("weight_kg, height_cm, and age_years must be positive")
    base = 10.0 * weight_kg + 6.25 * height_cm - 5.0 * age_years
    return base + 5.0 if sex == BiologicalSex.MALE else base - 161.0


def calculate_bmi(weight_kg: float, height_cm: float) -> float:
    """Calculate body mass index in kg/m^2 (FR-001)."""
    _require_finite(weight_kg, "weight_kg")
    _require_finite(height_cm, "height_cm")
    if weight_kg <= 0.0 or height_cm <= 0.0:
        raise ValueError("weight_kg and height_cm must be positive")
    height_m = height_cm / 100.0
    return weight_kg / (height_m * height_m)


def derive_profile_metrics(profile: AthleteProfile) -> ProfileMetrics:
    """Compute RMR, BMI, experience stratum, and reduced-precision flags (FR-001, DEC-01)."""
    rmr = calculate_rmr_mifflin_st_jeor(
        weight_kg=profile.weight_kg,
        height_cm=profile.height_cm,
        age_years=profile.age_years,
        sex=profile.sex,
    )
    bmi = calculate_bmi(weight_kg=profile.weight_kg, height_cm=profile.height_cm)
    stratum = (
        ExperienceStratum.NOVICE
        if profile.training_experience_months < 12
        else ExperienceStratum.TRAINED
    )
    flags: list[str] = []
    if profile.sex == BiologicalSex.FEMALE:
        flags.append("female_population_prior_bias")
    if profile.age_years > 50:
        flags.append("age_over_50_reduced_precision")
    if profile.is_elite:
        flags.append("elite_athlete_reduced_precision")
    return ProfileMetrics(
        rmr_kcal=round(rmr, 2),
        bmi=round(bmi, 2),
        experience_stratum=stratum,
        reduced_precision_flags=tuple(flags),
    )


@dataclass(frozen=True, slots=True)
class DataSourceEpoch:
    """Tracks device or nutrition-logging regime changes (ADR-006, BR-003)."""

    epoch_id: UUID
    athlete_id: UUID
    domain: DataSourceEpochDomain
    source_label: str
    started_on: date
    recorded_at: datetime
    ended_on: date | None = None

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        if not self.source_label.strip():
            raise ValueError("source_label must be non-empty")
        if self.ended_on is not None and self.ended_on < self.started_on:
            raise ValueError("ended_on cannot precede started_on")


@dataclass(frozen=True, slots=True)
class WorkoutSetObs:
    """Raw strength set observation (FR-002, DEC-04)."""

    set_id: UUID
    session_id: UUID
    athlete_id: UUID
    obs_date: date
    recorded_at: datetime
    exercise_code: str
    set_order: int
    external_weight_kg: float
    reps: int
    rir: float | None = None
    is_key_set: bool = False
    qc_status: QCStatus = QCStatus.VALID

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        _require_finite(self.external_weight_kg, "external_weight_kg")
        if not self.exercise_code.strip():
            raise ValueError("exercise_code must be non-empty")
        if self.set_order < 1:
            raise ValueError(f"set_order must be >= 1, got {self.set_order}")
        if not (0.0 <= self.external_weight_kg <= 1000.0):
            raise ValueError(
                f"external_weight_kg must be in [0, 1000], got {self.external_weight_kg}"
            )
        if not (1 <= self.reps <= 100):
            raise ValueError(f"reps must be in [1, 100], got {self.reps}")
        if self.rir is not None:
            _require_finite(self.rir, "rir")
            if not (0.0 <= self.rir <= 10.0):
                raise ValueError(f"rir must be in [0, 10], got {self.rir}")


@dataclass(frozen=True, slots=True)
class WorkoutSessionObs:
    """Raw strength workout session observation (FR-002, FR-004)."""

    session_id: UUID
    athlete_id: UUID
    obs_date: date
    recorded_at: datetime
    duration_min: float
    sets: tuple[WorkoutSetObs, ...]
    srpe: float | None = None
    session_time_of_day: str | None = None

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        _require_finite(self.duration_min, "duration_min")
        if not (0.0 < self.duration_min <= 480.0):
            raise ValueError(f"duration_min must be in (0, 480], got {self.duration_min}")
        if self.srpe is not None:
            _require_finite(self.srpe, "srpe")
            if not (0.0 <= self.srpe <= 10.0):
                raise ValueError(f"srpe must be in [0, 10], got {self.srpe}")
        if self.session_time_of_day is not None and self.session_time_of_day not in {
            "morning",
            "afternoon",
            "evening",
        }:
            raise ValueError(
                "session_time_of_day must be 'morning', 'afternoon', 'evening', or None"
            )


@dataclass(frozen=True, slots=True)
class DailyBodyweightObs:
    """Raw daily bodyweight observation (FR-004, FR-005)."""

    athlete_id: UUID
    obs_date: date
    recorded_at: datetime
    weight_kg: float
    qc_status: QCStatus = QCStatus.VALID

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        _require_finite(self.weight_kg, "weight_kg")
        if not (25.0 <= self.weight_kg <= 300.0):
            raise ValueError(f"weight_kg must be in [25, 300], got {self.weight_kg}")


@dataclass(frozen=True, slots=True)
class DailyNutritionObs:
    """Raw daily nutrition observation supporting basic and full macro modes (FR-003, DEC-05)."""

    athlete_id: UUID
    obs_date: date
    recorded_at: datetime
    mode: NutritionMode
    calories_kcal: float
    protein_g: float
    fat_g: float | None = None
    carbs_g: float | None = None
    epoch_id: UUID | None = None
    qc_status: QCStatus = QCStatus.VALID

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        _require_finite(self.calories_kcal, "calories_kcal")
        _require_finite(self.protein_g, "protein_g")
        if not (0.0 < self.calories_kcal <= 15000.0):
            raise ValueError(f"calories_kcal must be in (0, 15000], got {self.calories_kcal}")
        if not (0.0 <= self.protein_g <= 600.0):
            raise ValueError(f"protein_g must be in [0, 600], got {self.protein_g}")
        if self.mode == NutritionMode.FULL and (self.fat_g is None or self.carbs_g is None):
            raise ValueError("fat_g and carbs_g are required in FULL nutrition mode")
        if self.fat_g is not None:
            _require_finite(self.fat_g, "fat_g")
            if not (0.0 <= self.fat_g <= 500.0):
                raise ValueError(f"fat_g must be in [0, 500], got {self.fat_g}")
        if self.carbs_g is not None:
            _require_finite(self.carbs_g, "carbs_g")
            if not (0.0 <= self.carbs_g <= 2000.0):
                raise ValueError(f"carbs_g must be in [0, 2000], got {self.carbs_g}")

    @property
    def fat_floor_check_enabled(self) -> bool:
        """Fat floor check is explicitly disabled in BASIC mode (FR-003, DEC-05)."""
        return self.mode == NutritionMode.FULL

    @property
    def carb_r0_adjustment_enabled(self) -> bool:
        """Carbohydrate water-shift R0 expansion is disabled in BASIC mode (FR-003, DEC-05)."""
        return self.mode == NutritionMode.FULL


@dataclass(frozen=True, slots=True)
class DailyRecoverySubjectiveObs:
    """Subjective daily check-in with strict 1-5 and 0-10 bounds (FR-004, DEC-06)."""

    athlete_id: UUID
    obs_date: date
    recorded_at: datetime
    sleep_hours: float | None = None
    sleep_quality: int | None = None
    fatigue: int | None = None
    stress: int | None = None
    joint_pain: int | None = None
    doms: int | None = None
    joint_pain_location: str | None = None

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        if self.sleep_hours is not None:
            _require_finite(self.sleep_hours, "sleep_hours")
            if not (0.0 <= self.sleep_hours <= 24.0):
                raise ValueError(f"sleep_hours must be in [0, 24], got {self.sleep_hours}")
        for name, val in (
            ("sleep_quality", self.sleep_quality),
            ("fatigue", self.fatigue),
            ("stress", self.stress),
        ):
            if val is not None and not (1 <= val <= 5):
                raise ValueError(f"{name} must be in [1, 5], got {val}")
        for name, val in (("joint_pain", self.joint_pain), ("doms", self.doms)):
            if val is not None and not (0 <= val <= 10):
                raise ValueError(f"{name} must be in [0, 10], got {val}")


@dataclass(frozen=True, slots=True)
class CardioSessionObs:
    """Cardio session observation for interference and NEAT context only (FR-004, BR-002).

    Intentionally omits tracker-estimated calories (forbidden by BR-002).
    """

    session_id: UUID
    athlete_id: UUID
    obs_date: date
    recorded_at: datetime
    modality: CardioModality
    duration_min: float
    srpe: float | None = None
    hours_from_lower_body_strength: float | None = None

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        _require_finite(self.duration_min, "duration_min")
        if not (0.0 < self.duration_min <= 600.0):
            raise ValueError(f"duration_min must be in (0, 600], got {self.duration_min}")
        if self.srpe is not None:
            _require_finite(self.srpe, "srpe")
            if not (0.0 <= self.srpe <= 10.0):
                raise ValueError(f"srpe must be in [0, 10], got {self.srpe}")
        if self.hours_from_lower_body_strength is not None:
            _require_finite(self.hours_from_lower_body_strength, "hours_from_lower_body_strength")
            if self.hours_from_lower_body_strength < 0.0:
                raise ValueError("hours_from_lower_body_strength must be >= 0")


@dataclass(frozen=True, slots=True)
class ContextEventObs:
    """Discrete contextual event affecting weight noise or epochs (FR-004, BR-003)."""

    event_id: UUID
    athlete_id: UUID
    obs_date: date
    recorded_at: datetime
    event_type: ContextEventType
    notes: str = ""

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")


@dataclass(frozen=True, slots=True)
class REDsScreeningObs:
    """IOC CAT2-aligned REDs/eating-disorder screening result (FR-015, DEC-06, AQ-005)."""

    screening_id: UUID
    athlete_id: UUID
    obs_date: date
    recorded_at: datetime
    positive_flags_count: int
    eating_disorder_risk_flag: bool = False
    flagged_domains: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_tz_aware(self.recorded_at, "recorded_at")
        if self.positive_flags_count < 0:
            raise ValueError("positive_flags_count must be >= 0")


def build_daily_grid(
    start_date: date,
    end_date: date,
    observations: Mapping[date, T],
) -> tuple[tuple[date, T | None], ...]:
    """Construct a regular daily calendar grid without hidden interpolation (FR-005, BR-003)."""
    if end_date < start_date:
        raise ValueError("end_date must be >= start_date")
    days = (end_date - start_date).days + 1
    return tuple(
        (start_date + timedelta(days=offset), observations.get(start_date + timedelta(days=offset)))
        for offset in range(days)
    )


def compute_completeness(grid: tuple[tuple[date, T | None], ...]) -> float:
    """Compute fraction of observed (non-None) days in a daily grid in [0.0, 1.0] (FR-005)."""
    if not grid:
        return 0.0
    observed = sum(1 for _, value in grid if value is not None)
    return observed / len(grid)
