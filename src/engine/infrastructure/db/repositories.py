"""Repository implementation enforcing athlete_id isolation and zero lookahead (T-07.2).

Covers ADR-004 (obs_date <= as_of_date AND recorded_at <= input_cutoff_ts),
NFR-006 (AEAD encryption for REDs screenings, GDPR export & hard delete),
TR-02 (lookahead bias prevention), TR-05 (sensitive data protection).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, date, datetime
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    CardioModality,
    CardioSessionObs,
    ContextEventObs,
    ContextEventType,
    DailyBodyweightObs,
    DailyNutritionObs,
    DailyRecoverySubjectiveObs,
    NutritionGoal,
    NutritionMode,
    QCStatus,
    REDsScreeningObs,
    TrainingGoal,
    WorkoutSessionObs,
    WorkoutSetObs,
)
from engine.domain.models.state import (
    AthleteOperationalModesState,
    AutonomyLevel,
    DecisionProposalDTO,
    EnergyBalanceState,
    RecoveryDomainState,
    StrengthDomainState,
)
from engine.infrastructure.security.aead import AEADCipher


def _iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("Timestamps must be timezone-aware UTC datetimes")
    return dt.astimezone(UTC).isoformat()


def _parse_iso_dt(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw)
    return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class SQLiteDataRepository:
    """DB-API 2.0 repository implementing DataRepositoryPort with strict causal cutoffs."""

    def __init__(self, conn: sqlite3.Connection, aead_cipher: AEADCipher) -> None:
        self._conn = conn
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._cipher = aead_cipher

    def create_athlete(
        self,
        athlete_id: UUID,
        timezone: str,
        created_at: datetime,
        telegram_user_hash: str | None = None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO athletes (athlete_id, telegram_user_hash, timezone, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (str(athlete_id), telegram_user_hash, timezone, _iso_utc(created_at)),
        )
        self._conn.commit()

    def get_athlete_timezone(self, athlete_id: UUID) -> str | None:
        row = self._conn.execute(
            "SELECT timezone FROM athletes WHERE athlete_id = ? AND deleted_at IS NULL",
            (str(athlete_id),),
        ).fetchone()
        return str(row["timezone"]) if row is not None else None

    def update_athlete_timezone(self, athlete_id: UUID, timezone: str) -> None:
        self._conn.execute(
            "UPDATE athletes SET timezone = ? WHERE athlete_id = ? AND deleted_at IS NULL",
            (timezone, str(athlete_id)),
        )
        self._conn.commit()

    def get_athlete_id_by_telegram_hash(self, telegram_user_hash: str) -> UUID | None:
        row = self._conn.execute(
            "SELECT athlete_id FROM athletes WHERE telegram_user_hash = ? AND deleted_at IS NULL",
            (telegram_user_hash,),
        ).fetchone()
        return UUID(row["athlete_id"]) if row is not None else None

    def save_profile(self, profile: AthleteProfile, effective_from: date) -> UUID:
        profile_id = uuid4()
        self._conn.execute(
            """
            INSERT INTO athlete_profile_history (
                profile_id, athlete_id, effective_from, age_years, sex, height_cm, weight_kg,
                training_experience_months, training_goal, nutrition_goal, nutrition_mode,
                weekly_frequency, is_pregnant, has_eating_disorder_history, recorded_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(profile_id),
                str(profile.athlete_id),
                effective_from.isoformat(),
                profile.age_years,
                profile.sex.value,
                profile.height_cm,
                profile.weight_kg,
                profile.training_experience_months,
                profile.training_goal.value,
                profile.nutrition_goal.value,
                profile.nutrition_mode.value,
                profile.weekly_frequency,
                1 if profile.is_pregnant else 0,
                1 if profile.has_eating_disorder_history else 0,
                _iso_utc(profile.recorded_at),
            ),
        )
        self._conn.commit()
        return profile_id

    def get_latest_profile(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> AthleteProfile | None:
        row = self._conn.execute(
            """
            SELECT * FROM athlete_profile_history
            WHERE athlete_id = ?
              AND effective_from <= ?
              AND recorded_at <= ?
            ORDER BY effective_from DESC, recorded_at DESC
            LIMIT 1
            """,
            (str(athlete_id), as_of_date.isoformat(), _iso_utc(input_cutoff_ts)),
        ).fetchone()
        if row is None:
            return None
        return AthleteProfile(
            athlete_id=UUID(row["athlete_id"]),
            age_years=int(row["age_years"]),
            sex=BiologicalSex(row["sex"]),
            height_cm=float(row["height_cm"]),
            weight_kg=float(row["weight_kg"]),
            training_experience_months=int(row["training_experience_months"]),
            training_goal=TrainingGoal(row["training_goal"]),
            nutrition_goal=NutritionGoal(row["nutrition_goal"]),
            nutrition_mode=NutritionMode(row["nutrition_mode"]),
            weekly_frequency=int(row["weekly_frequency"]),
            recorded_at=_parse_iso_dt(row["recorded_at"]),
            is_pregnant=bool(row["is_pregnant"]),
            has_eating_disorder_history=bool(row["has_eating_disorder_history"]),
        )

    def save_workout_session(self, session: WorkoutSessionObs) -> None:
        self._conn.execute(
            """
            INSERT INTO workout_sessions (
                session_id, athlete_id, obs_date, recorded_at, duration_min, session_rpe
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(session.session_id),
                str(session.athlete_id),
                session.obs_date.isoformat(),
                _iso_utc(session.recorded_at),
                session.duration_min,
                session.srpe,
            ),
        )
        for s in session.sets:
            self._conn.execute(
                """
                INSERT INTO workout_sets (
                    set_id, session_id, athlete_id, obs_date, recorded_at, exercise_code,
                    set_index, external_weight_kg, reps, rir, is_anchor, qc_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(s.set_id),
                    str(session.session_id),
                    str(s.athlete_id),
                    s.obs_date.isoformat(),
                    _iso_utc(s.recorded_at),
                    s.exercise_code,
                    s.set_order,
                    s.external_weight_kg,
                    s.reps,
                    s.rir,
                    1 if s.is_key_set else 0,
                    s.qc_status.value,
                ),
            )
        self._conn.commit()

    def list_workout_sessions(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[WorkoutSessionObs]:
        cutoff_str = _iso_utc(input_cutoff_ts)
        s_rows = self._conn.execute(
            """
            SELECT * FROM workout_sessions
            WHERE athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
            ORDER BY obs_date ASC, recorded_at ASC
            """,
            (str(athlete_id), as_of_date.isoformat(), cutoff_str),
        ).fetchall()
        sessions: list[WorkoutSessionObs] = []
        for sr in s_rows:
            set_rows = self._conn.execute(
                """
                SELECT * FROM workout_sets
                WHERE session_id = ? AND athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
                ORDER BY set_index ASC
                """,
                (sr["session_id"], str(athlete_id), as_of_date.isoformat(), cutoff_str),
            ).fetchall()
            sets = tuple(
                WorkoutSetObs(
                    set_id=UUID(r["set_id"]),
                    session_id=UUID(r["session_id"]),
                    athlete_id=UUID(r["athlete_id"]),
                    obs_date=date.fromisoformat(r["obs_date"]),
                    recorded_at=_parse_iso_dt(r["recorded_at"]),
                    exercise_code=str(r["exercise_code"]),
                    set_order=int(r["set_index"]),
                    external_weight_kg=float(r["external_weight_kg"]),
                    reps=int(r["reps"]),
                    rir=float(r["rir"]) if r["rir"] is not None else None,
                    is_key_set=bool(r["is_anchor"]),
                    qc_status=QCStatus(r["qc_status"]),
                )
                for r in set_rows
            )
            sessions.append(
                WorkoutSessionObs(
                    session_id=UUID(sr["session_id"]),
                    athlete_id=UUID(sr["athlete_id"]),
                    obs_date=date.fromisoformat(sr["obs_date"]),
                    recorded_at=_parse_iso_dt(sr["recorded_at"]),
                    duration_min=float(sr["duration_min"]),
                    sets=sets,
                    srpe=float(sr["session_rpe"]) if sr["session_rpe"] is not None else None,
                )
            )
        return sessions

    def save_bodyweight(self, obs: DailyBodyweightObs) -> UUID:
        bw_id = uuid4()
        self._conn.execute(
            """
            INSERT INTO daily_bodyweight (bw_id, athlete_id, obs_date, recorded_at, weight_kg, qc_status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(bw_id),
                str(obs.athlete_id),
                obs.obs_date.isoformat(),
                _iso_utc(obs.recorded_at),
                obs.weight_kg,
                obs.qc_status.value,
            ),
        )
        self._conn.commit()
        return bw_id

    def list_bodyweights(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[DailyBodyweightObs]:
        rows = self._conn.execute(
            """
            SELECT * FROM daily_bodyweight
            WHERE athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
            ORDER BY obs_date ASC, recorded_at ASC
            """,
            (str(athlete_id), as_of_date.isoformat(), _iso_utc(input_cutoff_ts)),
        ).fetchall()
        return [
            DailyBodyweightObs(
                athlete_id=UUID(r["athlete_id"]),
                obs_date=date.fromisoformat(r["obs_date"]),
                recorded_at=_parse_iso_dt(r["recorded_at"]),
                weight_kg=float(r["weight_kg"]),
                qc_status=QCStatus(r["qc_status"]),
            )
            for r in rows
        ]

    def save_nutrition(self, obs: DailyNutritionObs) -> UUID:
        nid = uuid4()
        self._conn.execute(
            """
            INSERT INTO daily_nutrition (
                nutrition_id, athlete_id, obs_date, recorded_at, mode,
                calories_kcal, protein_g, fat_g, carbs_g, epoch_id, qc_status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(nid),
                str(obs.athlete_id),
                obs.obs_date.isoformat(),
                _iso_utc(obs.recorded_at),
                obs.mode.value,
                obs.calories_kcal,
                obs.protein_g,
                obs.fat_g,
                obs.carbs_g,
                str(obs.epoch_id) if obs.epoch_id is not None else None,
                obs.qc_status.value,
            ),
        )
        self._conn.commit()
        return nid

    def list_nutrition(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[DailyNutritionObs]:
        rows = self._conn.execute(
            """
            SELECT * FROM daily_nutrition
            WHERE athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
            ORDER BY obs_date ASC, recorded_at ASC
            """,
            (str(athlete_id), as_of_date.isoformat(), _iso_utc(input_cutoff_ts)),
        ).fetchall()
        return [
            DailyNutritionObs(
                athlete_id=UUID(r["athlete_id"]),
                obs_date=date.fromisoformat(r["obs_date"]),
                recorded_at=_parse_iso_dt(r["recorded_at"]),
                mode=NutritionMode(r["mode"]),
                calories_kcal=float(r["calories_kcal"]),
                protein_g=float(r["protein_g"]),
                fat_g=float(r["fat_g"]) if r["fat_g"] is not None else None,
                carbs_g=float(r["carbs_g"]) if r["carbs_g"] is not None else None,
                epoch_id=UUID(r["epoch_id"]) if r["epoch_id"] is not None else None,
                qc_status=QCStatus(r["qc_status"]),
            )
            for r in rows
        ]

    def save_recovery(self, obs: DailyRecoverySubjectiveObs) -> UUID:
        rid = uuid4()
        self._conn.execute(
            """
            INSERT INTO daily_recovery_subjective (
                recovery_id, athlete_id, obs_date, recorded_at,
                sleep_hours, sleep_quality, fatigue, stress,
                joint_pain, doms, joint_pain_location
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(rid),
                str(obs.athlete_id),
                obs.obs_date.isoformat(),
                _iso_utc(obs.recorded_at),
                obs.sleep_hours,
                obs.sleep_quality,
                obs.fatigue,
                obs.stress,
                obs.joint_pain,
                obs.doms,
                obs.joint_pain_location,
            ),
        )
        self._conn.commit()
        return rid

    def list_recovery(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[DailyRecoverySubjectiveObs]:
        rows = self._conn.execute(
            """
            SELECT * FROM daily_recovery_subjective
            WHERE athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
            ORDER BY obs_date ASC, recorded_at ASC
            """,
            (str(athlete_id), as_of_date.isoformat(), _iso_utc(input_cutoff_ts)),
        ).fetchall()
        return [
            DailyRecoverySubjectiveObs(
                athlete_id=UUID(r["athlete_id"]),
                obs_date=date.fromisoformat(r["obs_date"]),
                recorded_at=_parse_iso_dt(r["recorded_at"]),
                sleep_hours=float(r["sleep_hours"]) if r["sleep_hours"] is not None else None,
                sleep_quality=int(r["sleep_quality"]) if r["sleep_quality"] is not None else None,
                fatigue=int(r["fatigue"]) if r["fatigue"] is not None else None,
                stress=int(r["stress"]) if r["stress"] is not None else None,
                joint_pain=int(r["joint_pain"]) if r["joint_pain"] is not None else None,
                doms=int(r["doms"]) if r["doms"] is not None else None,
                joint_pain_location=(
                    str(r["joint_pain_location"]) if r["joint_pain_location"] is not None else None
                ),
            )
            for r in rows
        ]

    def save_cardio(self, obs: CardioSessionObs) -> None:
        self._conn.execute(
            """
            INSERT INTO cardio_sessions (
                cardio_id, athlete_id, obs_date, recorded_at, modality,
                duration_min, session_rpe, hours_from_lower_body_strength
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(obs.session_id),
                str(obs.athlete_id),
                obs.obs_date.isoformat(),
                _iso_utc(obs.recorded_at),
                obs.modality.value,
                obs.duration_min,
                obs.srpe,
                obs.hours_from_lower_body_strength,
            ),
        )
        self._conn.commit()

    def list_cardio(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[CardioSessionObs]:
        rows = self._conn.execute(
            """
            SELECT * FROM cardio_sessions
            WHERE athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
            ORDER BY obs_date ASC, recorded_at ASC
            """,
            (str(athlete_id), as_of_date.isoformat(), _iso_utc(input_cutoff_ts)),
        ).fetchall()
        return [
            CardioSessionObs(
                session_id=UUID(r["cardio_id"]),
                athlete_id=UUID(r["athlete_id"]),
                obs_date=date.fromisoformat(r["obs_date"]),
                recorded_at=_parse_iso_dt(r["recorded_at"]),
                modality=CardioModality(r["modality"]),
                duration_min=float(r["duration_min"]),
                srpe=float(r["session_rpe"]) if r["session_rpe"] is not None else None,
                hours_from_lower_body_strength=(
                    float(r["hours_from_lower_body_strength"])
                    if r["hours_from_lower_body_strength"] is not None
                    else None
                ),
            )
            for r in rows
        ]

    def save_context_event(self, obs: ContextEventObs) -> None:
        self._conn.execute(
            """
            INSERT INTO context_events (
                event_id, athlete_id, obs_date, recorded_at, event_type, duration_days, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(obs.event_id),
                str(obs.athlete_id),
                obs.obs_date.isoformat(),
                _iso_utc(obs.recorded_at),
                obs.event_type.value,
                1,
                obs.notes,
            ),
        )
        self._conn.commit()

    def list_context_events(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[ContextEventObs]:
        rows = self._conn.execute(
            """
            SELECT * FROM context_events
            WHERE athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
            ORDER BY obs_date ASC, recorded_at ASC
            """,
            (str(athlete_id), as_of_date.isoformat(), _iso_utc(input_cutoff_ts)),
        ).fetchall()
        return [
            ContextEventObs(
                event_id=UUID(r["event_id"]),
                athlete_id=UUID(r["athlete_id"]),
                obs_date=date.fromisoformat(r["obs_date"]),
                recorded_at=_parse_iso_dt(r["recorded_at"]),
                event_type=ContextEventType(r["event_type"]),
                notes=str(r["notes"]) if r["notes"] is not None else None,
            )
            for r in rows
        ]

    def save_reds_screening(
        self, obs: REDsScreeningObs, raw_answers: dict[str, object]
    ) -> None:
        aad = f"reds:{obs.athlete_id}:{obs.screening_id}"
        blob, key_ver = self._cipher.encrypt_json(raw_answers, aad)
        self._conn.execute(
            """
            INSERT INTO reds_screenings (
                screening_id, athlete_id, obs_date, recorded_at,
                positive_flags_count, answers_encrypted, key_version
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(obs.screening_id),
                str(obs.athlete_id),
                obs.obs_date.isoformat(),
                _iso_utc(obs.recorded_at),
                obs.positive_flags_count,
                blob,
                key_ver,
            ),
        )
        self._conn.commit()

    def get_latest_reds_screening(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> tuple[REDsScreeningObs, dict[str, object]] | None:
        row = self._conn.execute(
            """
            SELECT * FROM reds_screenings
            WHERE athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
            ORDER BY obs_date DESC, recorded_at DESC
            LIMIT 1
            """,
            (str(athlete_id), as_of_date.isoformat(), _iso_utc(input_cutoff_ts)),
        ).fetchone()
        if row is None:
            return None
        aad = f"reds:{row['athlete_id']}:{row['screening_id']}"
        answers = self._cipher.decrypt_json(bytes(row["answers_encrypted"]), aad, str(row["key_version"]))
        obs = REDsScreeningObs(
            screening_id=UUID(row["screening_id"]),
            athlete_id=UUID(row["athlete_id"]),
            obs_date=date.fromisoformat(row["obs_date"]),
            recorded_at=_parse_iso_dt(row["recorded_at"]),
            positive_flags_count=int(row["positive_flags_count"]),
        )
        return obs, answers

    def save_calculation_run(
        self,
        run_id: UUID,
        athlete_id: UUID,
        as_of_date: date,
        input_cutoff_ts: datetime,
        algo_version_set_json: str,
        is_replay: bool,
        created_at: datetime,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO calculation_runs (
                run_id, athlete_id, as_of_date, input_cutoff_ts,
                algo_version_set_json, is_replay, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(run_id),
                str(athlete_id),
                as_of_date.isoformat(),
                _iso_utc(input_cutoff_ts),
                algo_version_set_json,
                1 if is_replay else 0,
                _iso_utc(created_at),
            ),
        )
        self._conn.commit()

    def save_computed_states_and_proposals(
        self,
        run_id: UUID,
        athlete_id: UUID,
        as_of_date: date,
        strength_state: StrengthDomainState | None,
        energy_state: EnergyBalanceState | None,
        recovery_state: RecoveryDomainState | None,
        modes: AthleteOperationalModesState,
        proposals: Sequence[DecisionProposalDTO],
        is_replay: bool = False,
    ) -> None:
        if strength_state is not None:
            for a in strength_state.anchors:
                self._conn.execute(
                    """
                    INSERT INTO strength_anchor_states (
                        state_id, run_id, athlete_id, as_of_date, exercise_code,
                        anchor_series_epoch, e1rm_kg, e1rm_sigma_kg,
                        theil_sen_slope_pct_per_week, theil_sen_ci90_low, theil_sen_ci90_high,
                        cusum_neg, pelt_changepoint_detected, weeks_without_progress, sample_count
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        str(run_id),
                        str(athlete_id),
                        as_of_date.isoformat(),
                        a.exercise_code,
                        str(a.anchor_series_epoch),
                        a.e1rm_kg,
                        a.e1rm_sigma_kg,
                        a.theil_sen_slope_pct_per_week,
                        a.theil_sen_ci90_low,
                        a.theil_sen_ci90_high,
                        a.cusum_neg,
                        1 if a.pelt_changepoint_detected else 0,
                        a.weeks_without_progress,
                        a.sample_count,
                    ),
                )

        if energy_state is not None:
            self._conn.execute(
                """
                INSERT INTO energy_balance_states (
                    state_id, run_id, athlete_id, as_of_date, weight_kg_mean,
                    apparent_tdee_kcal, p_ww, p_we, p_ee,
                    forecast_w_14d_kg, forecast_w_28d_kg,
                    underreporting_suspect_flag, scale_contradiction_flag
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    str(run_id),
                    str(athlete_id),
                    as_of_date.isoformat(),
                    energy_state.weight_kg_mean,
                    energy_state.apparent_tdee_kcal,
                    energy_state.p_ww,
                    energy_state.p_we,
                    energy_state.p_ee,
                    energy_state.forecast_w_14d_kg,
                    energy_state.forecast_w_28d_kg,
                    1 if energy_state.underreporting_suspect_flag else 0,
                    1 if energy_state.scale_contradiction_flag else 0,
                ),
            )

        if recovery_state is not None:
            for ch in recovery_state.channels:
                self._conn.execute(
                    """
                    INSERT INTO recovery_channel_states (
                        state_id, run_id, athlete_id, as_of_date, channel_name,
                        acute_value, chronic_mean_7d, baseline_median, baseline_mad,
                        modified_z, shrinkage_weight, zone, consecutive_days_in_zone
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        str(run_id),
                        str(athlete_id),
                        as_of_date.isoformat(),
                        ch.channel_name,
                        ch.acute_value,
                        ch.chronic_7d_mean,
                        ch.baseline_median,
                        ch.baseline_mad,
                        ch.modified_z,
                        ch.shrinkage_weight,
                        ch.zone.value,
                        ch.consecutive_days_in_zone,
                    ),
                )

        self._conn.execute(
            """
            INSERT INTO athlete_operational_modes (
                mode_id, run_id, athlete_id, as_of_date, phase,
                training_mode, nutrition_mode, hard_abstention_reasons_json, safety_flags_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid4()),
                str(run_id),
                str(athlete_id),
                as_of_date.isoformat(),
                modes.phase.value,
                modes.training_mode.value,
                modes.nutrition_mode.value,
                json.dumps(list(modes.active_veto_reasons), ensure_ascii=False),
                json.dumps(list(modes.active_veto_reasons), ensure_ascii=False),
            ),
        )

        for p in proposals:
            req_conf = p.autonomy_level == AutonomyLevel.REQUIRES_CONFIRMATION
            stored_proposal_id = uuid5(run_id, str(p.proposal_id)) if is_replay else p.proposal_id
            self._conn.execute(
                """
                INSERT INTO recommendations_audit (
                    proposal_id, run_id, athlete_id, as_of_date, rule_id, action_code,
                    parameters_json, confidence, what_changed, why_signals,
                    next_review_condition, causal_lint_passed, requires_user_confirmation,
                    user_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(proposal_id) DO UPDATE SET
                    run_id = excluded.run_id,
                    parameters_json = excluded.parameters_json,
                    confidence = excluded.confidence,
                    what_changed = excluded.what_changed,
                    why_signals = excluded.why_signals,
                    next_review_condition = excluded.next_review_condition
                """,
                (
                    str(stored_proposal_id),
                    str(run_id),
                    str(athlete_id),
                    as_of_date.isoformat(),
                    p.rule_id.value,
                    p.action_code,
                    json.dumps(dict(p.parameters), ensure_ascii=False),
                    p.confidence.value,
                    p.explanation.action,
                    p.explanation.data_evidence,
                    p.explanation.caveat,
                    1 if p.causal_lint_passed else 0,
                    1 if req_conf else 0,
                    "pending" if req_conf else "auto_applied",
                ),
            )
        self._conn.commit()

    def list_recommendations(
        self, athlete_id: UUID, as_of_date: date | None = None
    ) -> list[dict[str, object]]:
        if as_of_date is not None:
            rows = self._conn.execute(
                """
                SELECT * FROM recommendations_audit
                WHERE athlete_id = ? AND as_of_date = ?
                ORDER BY as_of_date DESC
                """,
                (str(athlete_id), as_of_date.isoformat()),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT * FROM recommendations_audit
                WHERE athlete_id = ?
                ORDER BY as_of_date DESC
                """,
                (str(athlete_id),),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_recommendation_status(
        self, athlete_id: UUID, proposal_id: UUID, new_status: str, decided_at: datetime
    ) -> bool:
        cur = self._conn.execute(
            """
            UPDATE recommendations_audit
            SET user_status = ?, decided_at = ?
            WHERE athlete_id = ? AND proposal_id = ?
            """,
            (new_status, _iso_utc(decided_at), str(athlete_id), str(proposal_id)),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def update_observation_qc_status(
        self, athlete_id: UUID, table_name: str, obs_id: UUID, new_qc_status: str
    ) -> bool:
        pk_map = {
            "workout_sets": "set_id",
            "daily_bodyweight": "bw_id",
            "daily_nutrition": "nutrition_id",
        }
        if table_name not in pk_map:
            raise ValueError(f"Unsupported observation table for QC update: {table_name!r}")
        pk_col = pk_map[table_name]
        cur = self._conn.execute(
            f"UPDATE {table_name} SET qc_status = ? WHERE athlete_id = ? AND {pk_col} = ?",
            (new_qc_status, str(athlete_id), str(obs_id)),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def save_decision_verification(
        self,
        proposal_id: UUID,
        athlete_id: UUID,
        verified_on: date,
        horizon_days: int,
        expected_outcome: dict[str, object],
        observed_outcome: dict[str, object],
        outcome_status: str,
        notes: str | None = None,
    ) -> UUID:
        vid = uuid4()
        self._conn.execute(
            """
            INSERT INTO decision_verifications (
                verification_id, proposal_id, athlete_id, verified_on, horizon_days,
                expected_outcome_json, observed_outcome_json, outcome_status, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(vid),
                str(proposal_id),
                str(athlete_id),
                verified_on.isoformat(),
                horizon_days,
                json.dumps(expected_outcome, ensure_ascii=False, sort_keys=True),
                json.dumps(observed_outcome, ensure_ascii=False, sort_keys=True),
                outcome_status,
                notes,
            ),
        )
        self._conn.commit()
        return vid

    def list_decision_verifications(self, athlete_id: UUID) -> list[dict[str, object]]:
        rows = self._conn.execute(
            """
            SELECT * FROM decision_verifications
            WHERE athlete_id = ?
            ORDER BY verified_on DESC
            """,
            (str(athlete_id),),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_active_athletes(self) -> list[tuple[UUID, str]]:
        rows = self._conn.execute(
            "SELECT athlete_id, timezone FROM athletes WHERE deleted_at IS NULL ORDER BY created_at ASC"
        ).fetchall()
        return [(UUID(r["athlete_id"]), str(r["timezone"])) for r in rows]

    def export_athlete_bundle(self, athlete_id: UUID) -> dict[str, object]:
        """Return full portable JSON-serializable export for GDPR portability (NFR-006)."""
        aid = str(athlete_id)
        tables = (
            "athletes",
            "athlete_profile_history",
            "data_source_epochs",
            "workout_sessions",
            "workout_sets",
            "daily_bodyweight",
            "daily_nutrition",
            "daily_recovery_subjective",
            "cardio_sessions",
            "context_events",
            "calculation_runs",
            "strength_anchor_states",
            "energy_balance_states",
            "recovery_channel_states",
            "athlete_operational_modes",
            "recommendations_audit",
            "decision_verifications",
            "training_programs",
        )
        bundle: dict[str, object] = {"athlete_id": aid}
        for tbl in tables:
            rows = self._conn.execute(
                f"SELECT * FROM {tbl} WHERE athlete_id = ?", (aid,)
            ).fetchall()
            bundle[tbl] = [dict(r) for r in rows]

        # Decrypt REDs screenings for the athlete's own export
        reds_rows = self._conn.execute(
            "SELECT * FROM reds_screenings WHERE athlete_id = ?", (aid,)
        ).fetchall()
        reds_out: list[dict[str, object]] = []
        for r in reds_rows:
            aad = f"reds:{r['athlete_id']}:{r['screening_id']}"
            decrypted = self._cipher.decrypt_json(
                bytes(r["answers_encrypted"]), aad, str(r["key_version"])
            )
            reds_out.append(
                {
                    "screening_id": r["screening_id"],
                    "obs_date": r["obs_date"],
                    "recorded_at": r["recorded_at"],
                    "positive_flags_count": r["positive_flags_count"],
                    "answers": decrypted,
                }
            )
        bundle["reds_screenings"] = reds_out
        return bundle

    def get_training_program(self, athlete_id: UUID) -> dict[str, object] | None:
        row = self._conn.execute(
            "SELECT title, split_type, days_json, updated_at FROM training_programs WHERE athlete_id = ?",
            (str(athlete_id),),
        ).fetchone()
        if row is None:
            return None
        return {
            "title": str(row["title"]),
            "split_type": str(row["split_type"]),
            "days": json.loads(str(row["days_json"])),
            "updated_at": str(row["updated_at"]),
        }

    def save_training_program(
        self, athlete_id: UUID, program: dict[str, object], updated_at: datetime
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO training_programs (program_id, athlete_id, title, split_type, days_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(athlete_id) DO UPDATE SET
                title = excluded.title,
                split_type = excluded.split_type,
                days_json = excluded.days_json,
                updated_at = excluded.updated_at
            """,
            (
                str(uuid4()),
                str(athlete_id),
                str(program.get("title", "программа тренировок")),
                str(program.get("split_type", "custom")),
                json.dumps(program.get("days", []), ensure_ascii=False),
                _iso_utc(updated_at),
            ),
        )
        self._conn.commit()

    def delete_workout_set(self, athlete_id: UUID, set_id: UUID) -> bool:
        row = self._conn.execute(
            "SELECT session_id FROM workout_sets WHERE athlete_id = ? AND set_id = ?",
            (str(athlete_id), str(set_id)),
        ).fetchone()
        if row is None:
            return False
        session_id = str(row["session_id"])
        cur = self._conn.execute(
            "DELETE FROM workout_sets WHERE athlete_id = ? AND set_id = ?",
            (str(athlete_id), str(set_id)),
        )
        remaining = self._conn.execute(
            "SELECT COUNT(*) FROM workout_sets WHERE session_id = ?",
            (session_id,),
        ).fetchone()[0]
        if remaining == 0:
            self._conn.execute(
                "DELETE FROM workout_sessions WHERE athlete_id = ? AND session_id = ?",
                (str(athlete_id), session_id),
            )
        self._conn.commit()
        return cur.rowcount > 0

    def get_checkin_reminder(self, athlete_id: UUID) -> dict[str, object]:
        row = self._conn.execute(
            """
            SELECT telegram_chat_id, enabled, reminder_time, last_sent_on
            FROM checkin_reminders
            WHERE athlete_id = ?
            """,
            (str(athlete_id),),
        ).fetchone()
        if row is None:
            return {
                "enabled": False,
                "reminder_time": "08:30",
                "telegram_chat_id": None,
                "last_sent_on": None,
            }
        return {
            "enabled": bool(row["enabled"]),
            "reminder_time": str(row["reminder_time"]),
            "telegram_chat_id": int(row["telegram_chat_id"]) if row["telegram_chat_id"] is not None else None,
            "last_sent_on": str(row["last_sent_on"]) if row["last_sent_on"] is not None else None,
        }

    def upsert_checkin_reminder(
        self,
        athlete_id: UUID,
        *,
        updated_at: datetime,
        enabled: bool | None = None,
        reminder_time: str | None = None,
        telegram_chat_id: int | None = None,
    ) -> dict[str, object]:
        existing = self.get_checkin_reminder(athlete_id)
        next_enabled = existing["enabled"] if enabled is None else bool(enabled)
        next_time = str(existing["reminder_time"]) if reminder_time is None else reminder_time
        next_chat = existing["telegram_chat_id"] if telegram_chat_id is None else int(telegram_chat_id)
        self._conn.execute(
            """
            INSERT INTO checkin_reminders (
                athlete_id, telegram_chat_id, enabled, reminder_time, last_sent_on, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(athlete_id) DO UPDATE SET
                telegram_chat_id = excluded.telegram_chat_id,
                enabled = excluded.enabled,
                reminder_time = excluded.reminder_time,
                updated_at = excluded.updated_at
            """,
            (
                str(athlete_id),
                next_chat,
                1 if next_enabled else 0,
                next_time,
                existing["last_sent_on"],
                _iso_utc(updated_at),
            ),
        )
        self._conn.commit()
        return {
            "enabled": next_enabled,
            "reminder_time": next_time,
            "telegram_chat_id": next_chat,
            "last_sent_on": existing["last_sent_on"],
        }

    def list_due_checkin_reminders(self, now_utc: datetime) -> list[dict[str, object]]:
        rows = self._conn.execute(
            """
            SELECT r.athlete_id, r.telegram_chat_id, r.reminder_time, r.last_sent_on, a.timezone
            FROM checkin_reminders r
            JOIN athletes a ON a.athlete_id = r.athlete_id
            WHERE r.enabled = 1
              AND r.telegram_chat_id IS NOT NULL
              AND a.deleted_at IS NULL
            """
        ).fetchall()
        due: list[dict[str, object]] = []
        for r in rows:
            try:
                tz = ZoneInfo(str(r["timezone"]))
            except Exception:
                tz = UTC
            local_now = now_utc.astimezone(tz)
            local_date_iso = local_now.date().isoformat()
            if r["last_sent_on"] == local_date_iso:
                continue
            try:
                hh_str, mm_str = str(r["reminder_time"]).split(":", 1)
                rem_min = int(hh_str) * 60 + int(mm_str)
            except Exception:
                continue
            now_min = local_now.hour * 60 + local_now.minute
            diff = now_min - rem_min
            if not (0 <= diff < 60):
                continue
            already_checked = self._conn.execute(
                """
                SELECT 1 FROM daily_recovery_subjective
                WHERE athlete_id = ? AND obs_date = ?
                LIMIT 1
                """,
                (str(r["athlete_id"]), local_date_iso),
            ).fetchone()
            if already_checked is not None:
                continue
            due.append(
                {
                    "athlete_id": UUID(str(r["athlete_id"])),
                    "telegram_chat_id": int(r["telegram_chat_id"]),
                    "local_date": local_now.date(),
                    "reminder_time": str(r["reminder_time"]),
                }
            )
        return due

    def mark_checkin_reminder_sent(
        self, athlete_id: UUID, sent_date: date, updated_at: datetime
    ) -> None:
        self._conn.execute(
            """
            UPDATE checkin_reminders
            SET last_sent_on = ?, updated_at = ?
            WHERE athlete_id = ?
            """,
            (sent_date.isoformat(), _iso_utc(updated_at), str(athlete_id)),
        )
        self._conn.commit()

    def hard_delete_athlete(self, athlete_id: UUID) -> bool:
        """Cascade hard-delete all data for the specified athlete_id (NFR-006)."""
        cur = self._conn.execute(
            "DELETE FROM athletes WHERE athlete_id = ?", (str(athlete_id),)
        )
        self._conn.commit()
        return cur.rowcount > 0
