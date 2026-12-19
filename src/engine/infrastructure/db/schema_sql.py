"""Canonical SQL DDL specification for the 3-layer ER model (T-07.1).

Covers ADR-002 (PostgreSQL 16), ADR-004 (obs_date + input_cutoff_ts + Replay),
ADR-005 (DB-level CHECK constraints), BR-002 (no forbidden tracker columns),
BR-005 (weight_alpha IN (0.5, 1.0)), NFR-008 (causal_lint_passed = true).

Uses portable ANSI SQL types so the exact same schema and CHECK constraints can be
executed against PostgreSQL 16 in production and SQLite 3.53 in local integration tests.
"""

from __future__ import annotations

import sqlite3

ALL_TABLE_NAMES: tuple[str, ...] = (
    # Layer 1: Reference & Versions
    "athletes",
    "athlete_profile_history",
    "data_source_epochs",
    "exercises",
    "exercise_muscle_weights",
    "algorithm_versions",
    # Layer 2: Raw append-only observations
    "workout_sessions",
    "workout_sets",
    "daily_bodyweight",
    "daily_nutrition",
    "daily_recovery_subjective",
    "cardio_sessions",
    "context_events",
    "reds_screenings",
    "wearable_daily_metrics",
    # Layer 3: Computed states, forecasts & audit
    "calculation_runs",
    "strength_anchor_states",
    "energy_balance_states",
    "recovery_channel_states",
    "athlete_operational_modes",
    "recommendations_audit",
    "decision_verifications",
    "training_programs",
    "checkin_reminders",
)

DDL_STATEMENTS: tuple[str, ...] = (
    # --- Layer 1: Reference & Versions ---
    """
    CREATE TABLE IF NOT EXISTS athletes (
        athlete_id TEXT PRIMARY KEY,
        telegram_user_hash TEXT UNIQUE,
        timezone TEXT NOT NULL DEFAULT 'UTC',
        created_at TEXT NOT NULL,
        deleted_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS athlete_profile_history (
        profile_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        effective_from TEXT NOT NULL,
        age_years INTEGER NOT NULL CHECK (age_years BETWEEN 10 AND 110),
        sex TEXT NOT NULL CHECK (sex IN ('male', 'female')),
        height_cm REAL NOT NULL CHECK (height_cm BETWEEN 100.0 AND 250.0),
        weight_kg REAL NOT NULL CHECK (weight_kg BETWEEN 30.0 AND 300.0),
        training_experience_months INTEGER NOT NULL CHECK (training_experience_months >= 0),
        training_goal TEXT NOT NULL CHECK (training_goal IN ('hypertrophy', 'strength', 'powerbuilding', 'streetlifting')),
        nutrition_goal TEXT NOT NULL CHECK (nutrition_goal IN ('fat_loss', 'maintenance_recomp', 'muscle_gain')),
        nutrition_mode TEXT NOT NULL CHECK (nutrition_mode IN ('basic', 'full')),
        weekly_frequency INTEGER NOT NULL CHECK (weekly_frequency BETWEEN 1 AND 7),
        is_pregnant INTEGER NOT NULL DEFAULT 0 CHECK (is_pregnant IN (0, 1)),
        has_eating_disorder_history INTEGER NOT NULL DEFAULT 0 CHECK (has_eating_disorder_history IN (0, 1)),
        recorded_at TEXT NOT NULL
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_profile_athlete_date
        ON athlete_profile_history (athlete_id, effective_from, recorded_at);
    """,
    """
    CREATE TABLE IF NOT EXISTS data_source_epochs (
        epoch_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        domain TEXT NOT NULL CHECK (domain IN ('nutrition', 'wearable', 'strength_anchor')),
        source_name TEXT NOT NULL,
        precision_tier TEXT NOT NULL,
        started_on TEXT NOT NULL,
        ended_on TEXT,
        recorded_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS exercises (
        exercise_code TEXT PRIMARY KEY,
        display_name_ru TEXT NOT NULL,
        display_name_en TEXT NOT NULL,
        movement_pattern TEXT NOT NULL,
        is_anchor_eligible INTEGER NOT NULL CHECK (is_anchor_eligible IN (0, 1)),
        k_bw REAL NOT NULL CHECK (k_bw >= 0.0 AND k_bw <= 1.0),
        k_bw_evidence_status TEXT NOT NULL CHECK (k_bw_evidence_status IN ('not_applicable', 'force_plate_verified', 'biomechanical_approximation')),
        synonyms_json TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS exercise_muscle_weights (
        exercise_code TEXT NOT NULL REFERENCES exercises(exercise_code) ON DELETE CASCADE,
        muscle_group TEXT NOT NULL,
        weight_alpha REAL NOT NULL CHECK (weight_alpha IN (0.5, 1.0)),
        PRIMARY KEY (exercise_code, muscle_group)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS algorithm_versions (
        semver TEXT PRIMARY KEY,
        params_json TEXT NOT NULL,
        evidence_status TEXT NOT NULL CHECK (evidence_status IN ('mixed', 'scientific_fact', 'heuristic')),
        sha256_digest TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """,
    # --- Layer 2: Raw Observations (Append-Only, Zero Forbidden Metrics BR-002) ---
    """
    CREATE TABLE IF NOT EXISTS workout_sessions (
        session_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        duration_min REAL NOT NULL CHECK (duration_min > 0.0 AND duration_min <= 600.0),
        session_rpe REAL CHECK (session_rpe IS NULL OR (session_rpe >= 0.0 AND session_rpe <= 10.0))
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_workout_sessions_athlete_date
        ON workout_sessions (athlete_id, obs_date, recorded_at);
    """,
    """
    CREATE TABLE IF NOT EXISTS workout_sets (
        set_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES workout_sessions(session_id) ON DELETE CASCADE,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        exercise_code TEXT NOT NULL REFERENCES exercises(exercise_code),
        set_index INTEGER NOT NULL CHECK (set_index >= 1),
        external_weight_kg REAL NOT NULL CHECK (external_weight_kg >= 0.0 AND external_weight_kg <= 600.0),
        reps INTEGER NOT NULL CHECK (reps BETWEEN 1 AND 100),
        rir REAL CHECK (rir IS NULL OR (rir >= 0.0 AND rir <= 10.0)),
        is_anchor INTEGER NOT NULL DEFAULT 0 CHECK (is_anchor IN (0, 1)),
        qc_status TEXT NOT NULL DEFAULT 'valid'
            CHECK (qc_status IN ('valid', 'quarantined_outlier', 'confirmed_outlier', 'rejected'))
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_workout_sets_athlete_date
        ON workout_sets (athlete_id, obs_date, recorded_at);
    """,
    """
    CREATE TABLE IF NOT EXISTS daily_bodyweight (
        bw_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        weight_kg REAL NOT NULL CHECK (weight_kg BETWEEN 30.0 AND 300.0),
        qc_status TEXT NOT NULL DEFAULT 'valid'
            CHECK (qc_status IN ('valid', 'quarantined_outlier', 'confirmed_outlier', 'rejected'))
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_daily_bodyweight_athlete_date
        ON daily_bodyweight (athlete_id, obs_date, recorded_at);
    """,
    """
    CREATE TABLE IF NOT EXISTS daily_nutrition (
        nutrition_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        mode TEXT NOT NULL CHECK (mode IN ('basic', 'full')),
        calories_kcal REAL NOT NULL CHECK (calories_kcal BETWEEN 300.0 AND 12000.0),
        protein_g REAL NOT NULL CHECK (protein_g >= 0.0 AND protein_g <= 600.0),
        fat_g REAL CHECK (fat_g IS NULL OR (fat_g >= 0.0 AND fat_g <= 400.0)),
        carbs_g REAL CHECK (carbs_g IS NULL OR (carbs_g >= 0.0 AND carbs_g <= 1500.0)),
        epoch_id TEXT REFERENCES data_source_epochs(epoch_id),
        qc_status TEXT NOT NULL DEFAULT 'valid'
            CHECK (qc_status IN ('valid', 'quarantined_outlier', 'confirmed_outlier', 'rejected'))
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_daily_nutrition_athlete_date
        ON daily_nutrition (athlete_id, obs_date, recorded_at);
    """,
    """
    CREATE TABLE IF NOT EXISTS daily_recovery_subjective (
        recovery_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        sleep_hours REAL CHECK (sleep_hours IS NULL OR (sleep_hours >= 0.0 AND sleep_hours <= 24.0)),
        sleep_quality INTEGER CHECK (sleep_quality IS NULL OR sleep_quality BETWEEN 1 AND 5),
        fatigue INTEGER CHECK (fatigue IS NULL OR fatigue BETWEEN 1 AND 5),
        stress INTEGER CHECK (stress IS NULL OR stress BETWEEN 1 AND 5),
        joint_pain INTEGER CHECK (joint_pain IS NULL OR joint_pain BETWEEN 0 AND 10),
        doms INTEGER CHECK (doms IS NULL OR doms BETWEEN 1 AND 5),
        joint_pain_location TEXT
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_daily_recovery_athlete_date
        ON daily_recovery_subjective (athlete_id, obs_date, recorded_at);
    """,
    # BR-002: cardio_sessions physically omits any tracker-estimated calories column
    """
    CREATE TABLE IF NOT EXISTS cardio_sessions (
        cardio_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        modality TEXT NOT NULL CHECK (modality IN ('running', 'cycling', 'rowing', 'swimming', 'walking', 'other')),
        duration_min REAL NOT NULL CHECK (duration_min > 0.0 AND duration_min <= 600.0),
        session_rpe REAL CHECK (session_rpe IS NULL OR (session_rpe >= 0.0 AND session_rpe <= 10.0)),
        hours_from_lower_body_strength REAL CHECK (
            hours_from_lower_body_strength IS NULL OR hours_from_lower_body_strength >= 0.0
        )
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_cardio_athlete_date
        ON cardio_sessions (athlete_id, obs_date, recorded_at);
    """,
    """
    CREATE TABLE IF NOT EXISTS context_events (
        event_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        event_type TEXT NOT NULL CHECK (
            event_type IN (
                'creatine_start', 'menstruation_start', 'illness', 'flight_travel',
                'tracker_change', 'nutrition_mode_change', 'training_pause_start', 'training_pause_end'
            )
        ),
        duration_days INTEGER NOT NULL DEFAULT 1 CHECK (duration_days >= 1 AND duration_days <= 60),
        notes TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS reds_screenings (
        screening_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        positive_flags_count INTEGER NOT NULL CHECK (positive_flags_count >= 0),
        answers_encrypted BLOB NOT NULL,
        key_version TEXT NOT NULL
    );
    """,
    # BR-002 [v1.5+]: physically omits calories, REM/Deep sleep stages, BIA, and composite readiness
    """
    CREATE TABLE IF NOT EXISTS wearable_daily_metrics (
        metric_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        obs_date TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        epoch_id TEXT REFERENCES data_source_epochs(epoch_id),
        steps INTEGER CHECK (steps IS NULL OR steps >= 0),
        hrv_rmssd_ms REAL CHECK (hrv_rmssd_ms IS NULL OR hrv_rmssd_ms > 0.0),
        resting_hr_bpm REAL CHECK (resting_hr_bpm IS NULL OR (resting_hr_bpm BETWEEN 25.0 AND 220.0)),
        sleep_duration_min INTEGER CHECK (sleep_duration_min IS NULL OR (sleep_duration_min BETWEEN 0 AND 1440))
    );
    """,
    # --- Layer 3: Computed States, Forecasts & Audit ---
    """
    CREATE TABLE IF NOT EXISTS calculation_runs (
        run_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        as_of_date TEXT NOT NULL,
        input_cutoff_ts TEXT NOT NULL,
        algo_version_set_json TEXT NOT NULL,
        is_replay INTEGER NOT NULL DEFAULT 0 CHECK (is_replay IN (0, 1)),
        created_at TEXT NOT NULL
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_calculation_runs_athlete_date
        ON calculation_runs (athlete_id, as_of_date, is_replay);
    """,
    """
    CREATE TABLE IF NOT EXISTS strength_anchor_states (
        state_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES calculation_runs(run_id) ON DELETE CASCADE,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        as_of_date TEXT NOT NULL,
        exercise_code TEXT NOT NULL REFERENCES exercises(exercise_code),
        anchor_series_epoch TEXT NOT NULL,
        e1rm_kg REAL,
        e1rm_sigma_kg REAL,
        theil_sen_slope_pct_per_week REAL,
        theil_sen_ci90_low REAL,
        theil_sen_ci90_high REAL,
        cusum_neg REAL NOT NULL DEFAULT 0.0 CHECK (cusum_neg >= 0.0),
        pelt_changepoint_detected INTEGER NOT NULL DEFAULT 0 CHECK (pelt_changepoint_detected IN (0, 1)),
        weeks_without_progress INTEGER NOT NULL DEFAULT 0 CHECK (weeks_without_progress >= 0),
        sample_count INTEGER NOT NULL DEFAULT 0 CHECK (sample_count >= 0)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS energy_balance_states (
        state_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES calculation_runs(run_id) ON DELETE CASCADE,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        as_of_date TEXT NOT NULL,
        weight_kg_mean REAL NOT NULL,
        apparent_tdee_kcal REAL NOT NULL,
        p_ww REAL NOT NULL CHECK (p_ww >= 0.0),
        p_we REAL NOT NULL,
        p_ee REAL NOT NULL CHECK (p_ee >= 0.0),
        forecast_w_14d_kg REAL NOT NULL,
        forecast_w_28d_kg REAL NOT NULL,
        underreporting_suspect_flag INTEGER NOT NULL DEFAULT 0 CHECK (underreporting_suspect_flag IN (0, 1)),
        scale_contradiction_flag INTEGER NOT NULL DEFAULT 0 CHECK (scale_contradiction_flag IN (0, 1))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS recovery_channel_states (
        state_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES calculation_runs(run_id) ON DELETE CASCADE,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        as_of_date TEXT NOT NULL,
        channel_name TEXT NOT NULL,
        acute_value REAL,
        chronic_mean_7d REAL,
        baseline_median REAL,
        baseline_mad REAL,
        modified_z REAL,
        shrinkage_weight REAL NOT NULL CHECK (shrinkage_weight >= 0.0 AND shrinkage_weight <= 1.0),
        zone TEXT NOT NULL CHECK (zone IN ('green', 'yellow', 'amber', 'red', 'insufficient_data')),
        consecutive_days_in_zone INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_days_in_zone >= 0)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS athlete_operational_modes (
        mode_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES calculation_runs(run_id) ON DELETE CASCADE,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        as_of_date TEXT NOT NULL,
        phase TEXT NOT NULL,
        training_mode TEXT NOT NULL,
        nutrition_mode TEXT NOT NULL,
        hard_abstention_reasons_json TEXT NOT NULL,
        safety_flags_json TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS recommendations_audit (
        proposal_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES calculation_runs(run_id) ON DELETE CASCADE,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        as_of_date TEXT NOT NULL,
        rule_id TEXT NOT NULL CHECK (rule_id IN ('D1','D2','D3','D4','D5','D6','D7','D8','D9','D10')),
        action_code TEXT NOT NULL,
        parameters_json TEXT NOT NULL,
        confidence TEXT NOT NULL CHECK (confidence IN ('high', 'moderate', 'low', 'insufficient_data')),
        what_changed TEXT NOT NULL,
        why_signals TEXT NOT NULL,
        next_review_condition TEXT NOT NULL,
        causal_lint_passed INTEGER NOT NULL CHECK (causal_lint_passed = 1),
        requires_user_confirmation INTEGER NOT NULL DEFAULT 0 CHECK (requires_user_confirmation IN (0, 1)),
        user_status TEXT NOT NULL DEFAULT 'pending'
            CHECK (user_status IN ('pending', 'accepted', 'rejected', 'auto_applied', 'expired')),
        decided_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS decision_verifications (
        verification_id TEXT PRIMARY KEY,
        proposal_id TEXT NOT NULL REFERENCES recommendations_audit(proposal_id) ON DELETE CASCADE,
        athlete_id TEXT NOT NULL REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        verified_on TEXT NOT NULL,
        horizon_days INTEGER NOT NULL CHECK (horizon_days BETWEEN 7 AND 56),
        expected_outcome_json TEXT NOT NULL,
        observed_outcome_json TEXT NOT NULL,
        outcome_status TEXT NOT NULL CHECK (outcome_status IN ('matched', 'partial', 'diverged', 'insufficient_data')),
        notes TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS training_programs (
        program_id TEXT PRIMARY KEY,
        athlete_id TEXT NOT NULL UNIQUE REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        split_type TEXT NOT NULL,
        days_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS checkin_reminders (
        athlete_id TEXT PRIMARY KEY REFERENCES athletes(athlete_id) ON DELETE CASCADE,
        telegram_chat_id INTEGER,
        enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
        reminder_time TEXT NOT NULL DEFAULT '08:30',
        last_sent_on TEXT,
        updated_at TEXT NOT NULL
    );
    """,
)


def apply_ddl_to_sqlite(conn: sqlite3.Connection) -> None:
    """Apply full 3-layer schema with foreign keys enabled to a SQLite connection."""
    conn.execute("PRAGMA foreign_keys = ON;")
    for stmt in DDL_STATEMENTS:
        conn.execute(stmt)
    conn.commit()
