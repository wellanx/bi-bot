"""Immutable DTOs for 5-domain athlete state, operational modes, and decisions (T-02.2).

Covers FR-007, FR-013, FR-015, FR-017, BR-002, BR-009, BR-010, DEC-03, DEC-08.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID


def _require_finite(value: float, field_name: str) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{field_name} must be finite, got {value!r}")


def _require_unit_interval(value: float, field_name: str) -> None:
    _require_finite(value, field_name)
    if not (0.0 <= value <= 1.0):
        raise ValueError(f"{field_name} must be in [0.0, 1.0], got {value}")


class TrainingOperationalMode(StrEnum):
    COLD_START = "Cold_Start"
    ACTIVE_ADAPTIVE = "Active_Adaptive"
    DELOAD_OR_TAPER = "Deload_Or_Taper"
    SAFETY_RESTRICTED = "Safety_Restricted"
    ABSTENTION = "Abstention"


class NutritionOperationalMode(StrEnum):
    DISABLED = "Disabled"
    COLD_START = "Cold_Start"
    ACTIVE_ADAPTIVE = "Active_Adaptive"
    REDS_PAUSE_STABILIZATION = "REDs_Pause_Stabilization"
    HARD_ABSTENTION = "Hard_Abstention"


class PersonalizationPhase(StrEnum):
    PHASE_0_COLD_START = "phase_0_cold_start"  # < 14 days or < 4 sessions
    PHASE_1_CALIBRATION = "phase_1_calibration"  # 14-28 days
    PHASE_2_ADAPTIVE = "phase_2_adaptive"  # >= 6-8 weeks
    PHASE_3_NOF1 = "phase_3_nof1"  # >= 60-84 days, completeness >= 80%


class ChannelZone(StrEnum):
    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"
    INSUFFICIENT_DATA = "insufficient_data"


class ConfidenceLevel(StrEnum):
    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"


class AutonomyLevel(StrEnum):
    AUTO_TACTICAL = "auto_tactical"
    REQUIRES_CONFIRMATION = "requires_confirmation"
    HARD_SAFETY_VETO = "hard_safety_veto"


class DecisionRuleID(StrEnum):
    D1 = "D1"
    D2 = "D2"
    D3 = "D3"
    D4 = "D4"
    D5 = "D5"
    D6 = "D6"
    D7 = "D7"
    D8 = "D8"
    D9 = "D9"
    D10 = "D10"


@dataclass(frozen=True, slots=True)
class AthleteOperationalModesState:
    """Coupled finite-state machine modes for training and nutrition (FR-015, DEC-08)."""

    as_of_date: date
    training_mode: TrainingOperationalMode
    nutrition_mode: NutritionOperationalMode
    phase: PersonalizationPhase
    active_veto_reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AnchorExerciseState:
    """Full probabilistic strength state for an anchor exercise (FR-007, DEC-08)."""

    exercise_code: str
    anchor_series_epoch: UUID
    e1rm_kg: float | None
    e1rm_sigma_kg: float | None
    theil_sen_slope_pct_per_week: float | None
    theil_sen_ci90_low: float | None
    theil_sen_ci90_high: float | None
    cusum_neg: float
    pelt_changepoint_detected: bool
    weeks_without_progress: int
    sample_count: int

    def __post_init__(self) -> None:
        if not self.exercise_code.strip():
            raise ValueError("exercise_code must be non-empty")
        _require_finite(self.cusum_neg, "cusum_neg")
        if self.cusum_neg < 0.0:
            raise ValueError(f"cusum_neg must be >= 0, got {self.cusum_neg}")
        if self.weeks_without_progress < 0:
            raise ValueError("weeks_without_progress must be >= 0")
        if self.sample_count < 0:
            raise ValueError("sample_count must be >= 0")
        if self.e1rm_kg is not None:
            _require_finite(self.e1rm_kg, "e1rm_kg")
            if self.e1rm_kg <= 0.0:
                raise ValueError("e1rm_kg must be > 0")
        if self.e1rm_sigma_kg is not None:
            _require_finite(self.e1rm_sigma_kg, "e1rm_sigma_kg")
            if self.e1rm_sigma_kg < 0.0:
                raise ValueError("e1rm_sigma_kg must be >= 0")


@dataclass(frozen=True, slots=True)
class AccessoryExerciseState:
    """Lightweight strength tracking vector for accessory movements (FR-007, DEC-08)."""

    exercise_code: str
    last_working_weight_kg: float | None
    last_reps: int | None
    last_rir: float | None
    weekly_fractional_sets: float

    def __post_init__(self) -> None:
        if not self.exercise_code.strip():
            raise ValueError("exercise_code must be non-empty")
        _require_finite(self.weekly_fractional_sets, "weekly_fractional_sets")
        if self.weekly_fractional_sets < 0.0:
            raise ValueError("weekly_fractional_sets must be >= 0")


@dataclass(frozen=True, slots=True)
class StrengthDomainState:
    """Domain 1: Two-tier strength state and muscle volume snapshot (FR-007)."""

    as_of_date: date
    anchors: tuple[AnchorExerciseState, ...]
    accessories: tuple[AccessoryExerciseState, ...]
    weekly_muscle_volume: tuple[tuple[str, float], ...]
    session_adherence_14d: float
    cardio_interference_flags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_unit_interval(self.session_adherence_14d, "session_adherence_14d")


@dataclass(frozen=True, slots=True)
class EnergyBalanceState:
    """Domain 2: Kalman / Hall-EKF apparent TDEE state with full P_t matrix (FR-014, DEC-08)."""

    as_of_date: date
    weight_kg_mean: float
    apparent_tdee_kcal: float
    p_ww: float
    p_we: float
    p_ee: float
    forecast_w_14d_kg: float
    forecast_w_28d_kg: float
    scale_contradiction_flag: bool = False
    underreporting_suspect_flag: bool = False
    nutrition_epoch_id: UUID | None = None

    def __post_init__(self) -> None:
        for name, val in (
            ("weight_kg_mean", self.weight_kg_mean),
            ("apparent_tdee_kcal", self.apparent_tdee_kcal),
            ("p_ww", self.p_ww),
            ("p_we", self.p_we),
            ("p_ee", self.p_ee),
            ("forecast_w_14d_kg", self.forecast_w_14d_kg),
            ("forecast_w_28d_kg", self.forecast_w_28d_kg),
        ):
            _require_finite(val, name)
        if self.weight_kg_mean <= 0.0:
            raise ValueError("weight_kg_mean must be > 0")
        if self.apparent_tdee_kcal <= 0.0:
            raise ValueError("apparent_tdee_kcal must be > 0")
        if self.p_ww <= 0.0 or self.p_ee <= 0.0:
            raise ValueError("Covariance diagonal entries p_ww and p_ee must be > 0")
        if self.p_ww * self.p_ee - self.p_we * self.p_we < -1e-9:
            raise ValueError("Covariance matrix P_t must be positive semidefinite")

    @property
    def tdee_sigma_kcal(self) -> float:
        return math.sqrt(self.p_ee)

    @property
    def tdee_ci95_half_width_kcal(self) -> float:
        return 1.96 * self.tdee_sigma_kcal


@dataclass(frozen=True, slots=True)
class RecoveryChannelState:
    """Single independent MAA recovery channel (FR-013, BR-002)."""

    channel_name: str
    acute_value: float | None
    chronic_7d_mean: float | None
    baseline_median: float | None
    baseline_mad: float | None
    modified_z: float | None
    shrinkage_weight: float
    zone: ChannelZone
    consecutive_days_in_zone: int

    def __post_init__(self) -> None:
        if not self.channel_name.strip():
            raise ValueError("channel_name must be non-empty")
        _require_unit_interval(self.shrinkage_weight, "shrinkage_weight")
        if self.consecutive_days_in_zone < 0:
            raise ValueError("consecutive_days_in_zone must be >= 0")


@dataclass(frozen=True, slots=True)
class RecoveryDomainState:
    """Domain 3: Multidimensional independent recovery channels (FR-013, BR-002).

    Intentionally excludes any composite 0-100 readiness score (BR-002).
    """

    as_of_date: date
    channels: tuple[RecoveryChannelState, ...]
    acute_sleep_deprivation_flag: bool = False
    joint_pain_alert_count_7d: int = 0

    def __post_init__(self) -> None:
        if self.joint_pain_alert_count_7d < 0:
            raise ValueError("joint_pain_alert_count_7d must be >= 0")


@dataclass(frozen=True, slots=True)
class DataQualityState:
    """Domain 4: Completeness, MNAR, and context flags (FR-005, BR-003)."""

    as_of_date: date
    completeness_14d: float
    completeness_28d: float
    weight_obs_14d: int
    nutrition_obs_14d: int
    weekend_mnar_flag: bool = False
    active_water_shift_context: bool = False
    days_since_last_workout: int | None = None

    def __post_init__(self) -> None:
        _require_unit_interval(self.completeness_14d, "completeness_14d")
        _require_unit_interval(self.completeness_28d, "completeness_28d")
        if self.weight_obs_14d < 0 or self.nutrition_obs_14d < 0:
            raise ValueError("observation counts must be >= 0")
        if self.days_since_last_workout is not None and self.days_since_last_workout < 0:
            raise ValueError("days_since_last_workout must be >= 0")


@dataclass(frozen=True, slots=True)
class SafetyDomainState:
    """Domain 5: Clinical safety and REDs guardrail state (FR-015, BR-001)."""

    as_of_date: date
    hard_abstention_triggers: tuple[str, ...] = ()
    reds_flags_count: int = 0
    reds_pause_active: bool = False
    safety_restricted_triggers: tuple[str, ...] = ()
    eating_disorder_flag: bool = False

    def __post_init__(self) -> None:
        if self.reds_flags_count < 0:
            raise ValueError("reds_flags_count must be >= 0")


@dataclass(frozen=True, slots=True)
class AthleteStateSnapshot:
    """Complete 5-domain state snapshot plus operational modes at as_of_date."""

    athlete_id: UUID
    as_of_date: date
    operational_modes: AthleteOperationalModesState
    strength: StrengthDomainState
    energy_balance: EnergyBalanceState
    recovery: RecoveryDomainState
    data_quality: DataQualityState
    safety: SafetyDomainState


@dataclass(frozen=True, slots=True)
class ThreePartExplanation:
    """Mandatory 3-part recommendation explanation: Action -> Data -> Caveat (FR-017)."""

    action: str
    data_evidence: str
    caveat: str

    def __post_init__(self) -> None:
        if not self.action.strip():
            raise ValueError("action must be non-empty")
        if not self.data_evidence.strip():
            raise ValueError("data_evidence must be non-empty")
        if not self.caveat.strip():
            raise ValueError("caveat must be non-empty")


@dataclass(frozen=True, slots=True)
class DecisionProposalDTO:
    """Auditable recommendation proposal emitted by decision rules D1-D10 (FR-017, BR-010)."""

    proposal_id: UUID
    athlete_id: UUID
    as_of_date: date
    rule_id: DecisionRuleID
    autonomy_level: AutonomyLevel
    confidence: ConfidenceLevel
    action_code: str
    parameters: tuple[tuple[str, str | int | float | bool], ...]
    explanation: ThreePartExplanation
    causal_lint_passed: bool
    algorithm_version: str
    is_veto: bool = False

    def __post_init__(self) -> None:
        if not self.action_code.strip():
            raise ValueError("action_code must be non-empty")
        if not self.algorithm_version.strip():
            raise ValueError("algorithm_version must be non-empty")
        if self.rule_id == DecisionRuleID.D9 and self.autonomy_level != AutonomyLevel.HARD_SAFETY_VETO:
            raise ValueError("D9 proposals must use AutonomyLevel.HARD_SAFETY_VETO")
