"""SQLAlchemy 2.x ORM models for the 3-layer PostgreSQL 16 schema (T-07.1).

Covers ADR-002, ADR-004, ADR-005, BR-002, BR-005, NFR-008.
"""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base declarative class for all ORM tables."""


# --- Layer 1: Reference & Versions ---


class AthleteORM(Base):
    __tablename__ = "athletes"

    athlete_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    telegram_user_hash: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AthleteProfileHistoryORM(Base):
    __tablename__ = "athlete_profile_history"
    __table_args__ = (
        CheckConstraint("age_years BETWEEN 10 AND 110", name="ck_profile_age"),
        CheckConstraint("sex IN ('male', 'female')", name="ck_profile_sex"),
        CheckConstraint("height_cm BETWEEN 100.0 AND 250.0", name="ck_profile_height"),
        CheckConstraint("weight_kg BETWEEN 30.0 AND 300.0", name="ck_profile_weight"),
        CheckConstraint("training_experience_months >= 0", name="ck_profile_exp"),
        CheckConstraint(
            "training_goal IN ('hypertrophy', 'strength', 'powerbuilding', 'streetlifting')",
            name="ck_profile_tgoal",
        ),
        CheckConstraint(
            "nutrition_goal IN ('fat_loss', 'maintenance_recomp', 'muscle_gain')",
            name="ck_profile_ngoal",
        ),
        CheckConstraint("nutrition_mode IN ('basic', 'full')", name="ck_profile_nmode"),
        CheckConstraint("weekly_frequency BETWEEN 1 AND 7", name="ck_profile_freq"),
        Index("ix_profile_athlete_date", "athlete_id", "effective_from", "recorded_at"),
    )

    profile_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    age_years: Mapped[int] = mapped_column(Integer, nullable=False)
    sex: Mapped[str] = mapped_column(String(16), nullable=False)
    height_cm: Mapped[float] = mapped_column(Float, nullable=False)
    weight_kg: Mapped[float] = mapped_column(Float, nullable=False)
    training_experience_months: Mapped[int] = mapped_column(Integer, nullable=False)
    training_goal: Mapped[str] = mapped_column(String(32), nullable=False)
    nutrition_goal: Mapped[str] = mapped_column(String(32), nullable=False)
    nutrition_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    weekly_frequency: Mapped[int] = mapped_column(Integer, nullable=False)
    is_pregnant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    has_eating_disorder_history: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DataSourceEpochORM(Base):
    __tablename__ = "data_source_epochs"
    __table_args__ = (
        CheckConstraint(
            "domain IN ('nutrition', 'wearable', 'strength_anchor')",
            name="ck_epoch_domain",
        ),
    )

    epoch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    domain: Mapped[str] = mapped_column(String(32), nullable=False)
    source_name: Mapped[str] = mapped_column(String(128), nullable=False)
    precision_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    started_on: Mapped[date] = mapped_column(Date, nullable=False)
    ended_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExerciseORM(Base):
    __tablename__ = "exercises"
    __table_args__ = (
        CheckConstraint("k_bw >= 0.0 AND k_bw <= 1.0", name="ck_exercises_kbw"),
        CheckConstraint(
            "k_bw_evidence_status IN ('not_applicable', 'force_plate_verified', 'biomechanical_approximation')",
            name="ck_exercises_kbw_status",
        ),
    )

    exercise_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name_ru: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name_en: Mapped[str] = mapped_column(String(128), nullable=False)
    movement_pattern: Mapped[str] = mapped_column(String(64), nullable=False)
    is_anchor_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    k_bw: Mapped[float] = mapped_column(Float, nullable=False)
    k_bw_evidence_status: Mapped[str] = mapped_column(String(32), nullable=False)
    synonyms_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)


class ExerciseMuscleWeightORM(Base):
    __tablename__ = "exercise_muscle_weights"
    __table_args__ = (
        CheckConstraint("weight_alpha IN (0.5, 1.0)", name="ck_emw_weight_alpha"),
    )

    exercise_code: Mapped[str] = mapped_column(
        String(64), ForeignKey("exercises.exercise_code", ondelete="CASCADE"), primary_key=True
    )
    muscle_group: Mapped[str] = mapped_column(String(64), primary_key=True)
    weight_alpha: Mapped[float] = mapped_column(Float, nullable=False)


class AlgorithmVersionORM(Base):
    __tablename__ = "algorithm_versions"
    __table_args__ = (
        CheckConstraint(
            "evidence_status IN ('mixed', 'scientific_fact', 'heuristic')",
            name="ck_algo_evidence_status",
        ),
    )

    semver: Mapped[str] = mapped_column(String(32), primary_key=True)
    params_json: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    evidence_status: Mapped[str] = mapped_column(String(32), nullable=False)
    sha256_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# --- Layer 2: Raw Append-Only Observations ---


class WorkoutSessionORM(Base):
    __tablename__ = "workout_sessions"
    __table_args__ = (
        CheckConstraint("duration_min > 0.0 AND duration_min <= 600.0", name="ck_ws_duration"),
        CheckConstraint(
            "session_rpe IS NULL OR (session_rpe >= 0.0 AND session_rpe <= 10.0)",
            name="ck_ws_rpe",
        ),
        Index("ix_workout_sessions_athlete_date", "athlete_id", "obs_date", "recorded_at"),
    )

    session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_min: Mapped[float] = mapped_column(Float, nullable=False)
    session_rpe: Mapped[float | None] = mapped_column(Float, nullable=True)


class WorkoutSetORM(Base):
    __tablename__ = "workout_sets"
    __table_args__ = (
        CheckConstraint("set_index >= 1", name="ck_wset_index"),
        CheckConstraint(
            "external_weight_kg >= 0.0 AND external_weight_kg <= 600.0",
            name="ck_wset_weight",
        ),
        CheckConstraint("reps BETWEEN 1 AND 100", name="ck_wset_reps"),
        CheckConstraint("rir IS NULL OR (rir >= 0.0 AND rir <= 10.0)", name="ck_wset_rir"),
        CheckConstraint(
            "qc_status IN ('valid', 'quarantined_outlier', 'confirmed_outlier', 'rejected')",
            name="ck_wset_qc",
        ),
        Index("ix_workout_sets_athlete_date", "athlete_id", "obs_date", "recorded_at"),
    )

    set_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workout_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
    )
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    exercise_code: Mapped[str] = mapped_column(
        String(64), ForeignKey("exercises.exercise_code"), nullable=False
    )
    set_index: Mapped[int] = mapped_column(Integer, nullable=False)
    external_weight_kg: Mapped[float] = mapped_column(Float, nullable=False)
    reps: Mapped[int] = mapped_column(Integer, nullable=False)
    rir: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_anchor: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    qc_status: Mapped[str] = mapped_column(String(32), nullable=False, default="valid")


class DailyBodyweightORM(Base):
    __tablename__ = "daily_bodyweight"
    __table_args__ = (
        CheckConstraint("weight_kg BETWEEN 30.0 AND 300.0", name="ck_bw_weight"),
        CheckConstraint(
            "qc_status IN ('valid', 'quarantined_outlier', 'confirmed_outlier', 'rejected')",
            name="ck_bw_qc",
        ),
        Index("ix_daily_bodyweight_athlete_date", "athlete_id", "obs_date", "recorded_at"),
    )

    bw_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    weight_kg: Mapped[float] = mapped_column(Float, nullable=False)
    qc_status: Mapped[str] = mapped_column(String(32), nullable=False, default="valid")


class DailyNutritionORM(Base):
    __tablename__ = "daily_nutrition"
    __table_args__ = (
        CheckConstraint("mode IN ('basic', 'full')", name="ck_nutr_mode"),
        CheckConstraint("calories_kcal BETWEEN 300.0 AND 12000.0", name="ck_nutr_kcal"),
        CheckConstraint("protein_g >= 0.0 AND protein_g <= 600.0", name="ck_nutr_prot"),
        CheckConstraint("fat_g IS NULL OR (fat_g >= 0.0 AND fat_g <= 400.0)", name="ck_nutr_fat"),
        CheckConstraint(
            "carbs_g IS NULL OR (carbs_g >= 0.0 AND carbs_g <= 1500.0)", name="ck_nutr_carbs"
        ),
        CheckConstraint(
            "qc_status IN ('valid', 'quarantined_outlier', 'confirmed_outlier', 'rejected')",
            name="ck_nutr_qc",
        ),
        Index("ix_daily_nutrition_athlete_date", "athlete_id", "obs_date", "recorded_at"),
    )

    nutrition_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    calories_kcal: Mapped[float] = mapped_column(Float, nullable=False)
    protein_g: Mapped[float] = mapped_column(Float, nullable=False)
    fat_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    carbs_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    epoch_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("data_source_epochs.epoch_id"), nullable=True
    )
    qc_status: Mapped[str] = mapped_column(String(32), nullable=False, default="valid")


class DailyRecoverySubjectiveORM(Base):
    __tablename__ = "daily_recovery_subjective"
    __table_args__ = (
        CheckConstraint(
            "sleep_hours IS NULL OR (sleep_hours >= 0.0 AND sleep_hours <= 24.0)",
            name="ck_rec_sleep_hours",
        ),
        CheckConstraint(
            "sleep_quality IS NULL OR sleep_quality BETWEEN 1 AND 5", name="ck_rec_sleep_q"
        ),
        CheckConstraint("fatigue IS NULL OR fatigue BETWEEN 1 AND 5", name="ck_rec_fatigue"),
        CheckConstraint("stress IS NULL OR stress BETWEEN 1 AND 5", name="ck_rec_stress"),
        CheckConstraint(
            "joint_pain IS NULL OR joint_pain BETWEEN 0 AND 10", name="ck_rec_joint_pain"
        ),
        CheckConstraint("doms IS NULL OR doms BETWEEN 1 AND 5", name="ck_rec_doms"),
        Index("ix_daily_recovery_athlete_date", "athlete_id", "obs_date", "recorded_at"),
    )

    recovery_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sleep_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    sleep_quality: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fatigue: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stress: Mapped[int | None] = mapped_column(Integer, nullable=True)
    joint_pain: Mapped[int | None] = mapped_column(Integer, nullable=True)
    doms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    joint_pain_location: Mapped[str | None] = mapped_column(String(128), nullable=True)


class CardioSessionORM(Base):
    """BR-002: physically has no tracker-estimated calories column."""

    __tablename__ = "cardio_sessions"
    __table_args__ = (
        CheckConstraint(
            "modality IN ('running', 'cycling', 'rowing', 'swimming', 'walking', 'other')",
            name="ck_cardio_modality",
        ),
        CheckConstraint("duration_min > 0.0 AND duration_min <= 600.0", name="ck_cardio_dur"),
        CheckConstraint(
            "session_rpe IS NULL OR (session_rpe >= 0.0 AND session_rpe <= 10.0)",
            name="ck_cardio_rpe",
        ),
        CheckConstraint(
            "hours_from_lower_body_strength IS NULL OR hours_from_lower_body_strength >= 0.0",
            name="ck_cardio_sep",
        ),
        Index("ix_cardio_athlete_date", "athlete_id", "obs_date", "recorded_at"),
    )

    cardio_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    modality: Mapped[str] = mapped_column(String(32), nullable=False)
    duration_min: Mapped[float] = mapped_column(Float, nullable=False)
    session_rpe: Mapped[float | None] = mapped_column(Float, nullable=True)
    hours_from_lower_body_strength: Mapped[float | None] = mapped_column(Float, nullable=True)


class ContextEventORM(Base):
    __tablename__ = "context_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('creatine_start','menstruation_start','illness','flight_travel',"
            "'tracker_change','nutrition_mode_change','training_pause_start','training_pause_end')",
            name="ck_context_type",
        ),
        CheckConstraint("duration_days >= 1 AND duration_days <= 60", name="ck_context_dur"),
    )

    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    duration_days: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class REDsScreeningORM(Base):
    __tablename__ = "reds_screenings"
    __table_args__ = (CheckConstraint("positive_flags_count >= 0", name="ck_reds_flags"),)

    screening_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    positive_flags_count: Mapped[int] = mapped_column(Integer, nullable=False)
    answers_encrypted: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_version: Mapped[str] = mapped_column(String(32), nullable=False)


class WearableDailyMetricORM(Base):
    """BR-002 [v1.5+]: physically has no calories, REM/Deep sleep stages, BIA, or readiness score."""

    __tablename__ = "wearable_daily_metrics"
    __table_args__ = (
        CheckConstraint("steps IS NULL OR steps >= 0", name="ck_wear_steps"),
        CheckConstraint("hrv_rmssd_ms IS NULL OR hrv_rmssd_ms > 0.0", name="ck_wear_hrv"),
        CheckConstraint(
            "resting_hr_bpm IS NULL OR (resting_hr_bpm BETWEEN 25.0 AND 220.0)",
            name="ck_wear_rhr",
        ),
        CheckConstraint(
            "sleep_duration_min IS NULL OR (sleep_duration_min BETWEEN 0 AND 1440)",
            name="ck_wear_sleep",
        ),
    )

    metric_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    obs_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    epoch_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("data_source_epochs.epoch_id"), nullable=True
    )
    steps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hrv_rmssd_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    resting_hr_bpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    sleep_duration_min: Mapped[int | None] = mapped_column(Integer, nullable=True)


# --- Layer 3: Computed States, Forecasts & Audit ---


class CalculationRunORM(Base):
    __tablename__ = "calculation_runs"
    __table_args__ = (
        Index("ix_calculation_runs_athlete_date", "athlete_id", "as_of_date", "is_replay"),
    )

    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    input_cutoff_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    algo_version_set_json: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    is_replay: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StrengthAnchorStateORM(Base):
    __tablename__ = "strength_anchor_states"
    __table_args__ = (
        CheckConstraint("cusum_neg >= 0.0", name="ck_sas_cusum"),
        CheckConstraint("weeks_without_progress >= 0", name="ck_sas_weeks"),
        CheckConstraint("sample_count >= 0", name="ck_sas_samples"),
    )

    state_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("calculation_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    exercise_code: Mapped[str] = mapped_column(
        String(64), ForeignKey("exercises.exercise_code"), nullable=False
    )
    anchor_series_epoch: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    e1rm_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    e1rm_sigma_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    theil_sen_slope_pct_per_week: Mapped[float | None] = mapped_column(Float, nullable=True)
    theil_sen_ci90_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    theil_sen_ci90_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    cusum_neg: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    pelt_changepoint_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    weeks_without_progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class EnergyBalanceStateORM(Base):
    __tablename__ = "energy_balance_states"
    __table_args__ = (
        CheckConstraint("p_ww >= 0.0", name="ck_eb_pww"),
        CheckConstraint("p_ee >= 0.0", name="ck_eb_pee"),
    )

    state_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("calculation_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    weight_kg_mean: Mapped[float] = mapped_column(Float, nullable=False)
    apparent_tdee_kcal: Mapped[float] = mapped_column(Float, nullable=False)
    p_ww: Mapped[float] = mapped_column(Float, nullable=False)
    p_we: Mapped[float] = mapped_column(Float, nullable=False)
    p_ee: Mapped[float] = mapped_column(Float, nullable=False)
    forecast_w_14d_kg: Mapped[float] = mapped_column(Float, nullable=False)
    forecast_w_28d_kg: Mapped[float] = mapped_column(Float, nullable=False)
    underreporting_suspect_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scale_contradiction_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class RecoveryChannelStateORM(Base):
    __tablename__ = "recovery_channel_states"
    __table_args__ = (
        CheckConstraint("shrinkage_weight >= 0.0 AND shrinkage_weight <= 1.0", name="ck_rcs_shrink"),
        CheckConstraint(
            "zone IN ('green', 'yellow', 'amber', 'red', 'insufficient_data')", name="ck_rcs_zone"
        ),
        CheckConstraint("consecutive_days_in_zone >= 0", name="ck_rcs_days"),
    )

    state_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("calculation_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    channel_name: Mapped[str] = mapped_column(String(64), nullable=False)
    acute_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    chronic_mean_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline_median: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline_mad: Mapped[float | None] = mapped_column(Float, nullable=True)
    modified_z: Mapped[float | None] = mapped_column(Float, nullable=True)
    shrinkage_weight: Mapped[float] = mapped_column(Float, nullable=False)
    zone: Mapped[str] = mapped_column(String(32), nullable=False)
    consecutive_days_in_zone: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AthleteOperationalModeORM(Base):
    __tablename__ = "athlete_operational_modes"

    mode_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("calculation_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    phase: Mapped[str] = mapped_column(String(64), nullable=False)
    training_mode: Mapped[str] = mapped_column(String(64), nullable=False)
    nutrition_mode: Mapped[str] = mapped_column(String(64), nullable=False)
    hard_abstention_reasons_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    safety_flags_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)


class RecommendationAuditORM(Base):
    """NFR-008: DB-level CHECK guarantees causal_lint_passed = true."""

    __tablename__ = "recommendations_audit"
    __table_args__ = (
        CheckConstraint(
            "rule_id IN ('D1','D2','D3','D4','D5','D6','D7','D8','D9','D10')",
            name="ck_rec_audit_rule",
        ),
        CheckConstraint(
            "confidence IN ('high', 'moderate', 'low', 'insufficient_data')",
            name="ck_rec_audit_conf",
        ),
        CheckConstraint("causal_lint_passed = true", name="ck_rec_audit_causal_lint"),
        CheckConstraint(
            "user_status IN ('pending', 'accepted', 'rejected', 'auto_applied', 'expired')",
            name="ck_rec_audit_status",
        ),
    )

    proposal_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("calculation_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    rule_id: Mapped[str] = mapped_column(String(8), nullable=False)
    action_code: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters_json: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    confidence: Mapped[str] = mapped_column(String(32), nullable=False)
    what_changed: Mapped[str] = mapped_column(Text, nullable=False)
    why_signals: Mapped[str] = mapped_column(Text, nullable=False)
    next_review_condition: Mapped[str] = mapped_column(Text, nullable=False)
    causal_lint_passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    requires_user_confirmation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    user_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DecisionVerificationORM(Base):
    __tablename__ = "decision_verifications"
    __table_args__ = (
        CheckConstraint("horizon_days BETWEEN 7 AND 56", name="ck_dv_horizon"),
        CheckConstraint(
            "outcome_status IN ('matched', 'partial', 'diverged', 'insufficient_data')",
            name="ck_dv_status",
        ),
    )

    verification_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    proposal_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("recommendations_audit.proposal_id", ondelete="CASCADE"),
        nullable=False,
    )
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("athletes.athlete_id", ondelete="CASCADE"), nullable=False
    )
    verified_on: Mapped[date] = mapped_column(Date, nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_outcome_json: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    observed_outcome_json: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    outcome_status: Mapped[str] = mapped_column(String(32), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class TrainingProgramORM(Base):
    __tablename__ = "training_programs"

    program_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("athletes.athlete_id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    split_type: Mapped[str] = mapped_column(String(64), nullable=False)
    days_json: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CheckinReminderORM(Base):
    __tablename__ = "checkin_reminders"

    athlete_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("athletes.athlete_id", ondelete="CASCADE"),
        primary_key=True,
    )
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reminder_time: Mapped[str] = mapped_column(String(5), nullable=False, default="08:30")
    last_sent_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
