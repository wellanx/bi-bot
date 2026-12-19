"""Framework-independent REST API facade for Telegram Mini App & Webhook (T-08.1).

Covers FR-017 (dashboard & audit), NFR-006 (WebApp initData -> JWT, athlete_id isolation,
JSON/CSV export, cascading hard delete), BR-002 (no forbidden wearable metrics),
DEC-09 (strict Russian lowercase UI strings, zero internal codes).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from engine.application.pipeline import AnalyticalPipelineOrchestrator, PipelineRequest
from engine.application.ports import Clock, DataRepositoryPort
from engine.application.services import (
    ConfirmationService,
    PrivacyPortabilityService,
    ProfileService,
)
from engine.domain.catalog import ExerciseCatalog, load_canonical_catalog
from engine.domain.config import AlgorithmVersionSet, build_default_v1_0_0
from engine.domain.math.e1rm import estimate_set_e1rm
from engine.domain.models.observations import (
    BiologicalSex,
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
from engine.domain.services.program_generator import generate_training_program
from engine.domain.services.strength_state import AnchorSeriesConfig
from engine.interfaces.api.auth import (
    AuthError,
    hash_telegram_user_id,
    issue_jwt,
    verify_jwt,
    verify_telegram_webapp_init_data,
    verify_webhook_secret,
)
from engine.interfaces.api.presenters import (
    format_channel_name,
    format_confidence,
    format_muscle_name,
    format_nutrition_mode,
    format_recovery_zone,
    format_rule_title,
    format_training_mode,
    format_verification_status,
    is_action_blocked_by_safety,
    is_safety_restricted,
    sanitize_user_text,
)


class ApiError(Exception):
    """Structured API error with HTTP status code."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ApiConfig:
    bot_token: str
    jwt_secret: str
    webhook_secret: str
    telegram_hash_salt: str = "adaptive-engine-tg-salt"
    jwt_ttl_seconds: int = 3600


class ApiFacade:
    """Implements all REST API operations with strict athlete_id JWT isolation."""

    def __init__(
        self,
        repo: DataRepositoryPort,
        clock: Clock,
        api_config: ApiConfig,
        catalog: ExerciseCatalog | None = None,
        algo_config: AlgorithmVersionSet | None = None,
    ) -> None:
        self._repo = repo
        self._clock = clock
        self._cfg = api_config
        self._catalog = catalog or load_canonical_catalog()
        self._algo_cfg = algo_config or build_default_v1_0_0()
        self._profiles = ProfileService(repo=repo, clock=clock)
        self._confirmations = ConfirmationService(repo=repo, clock=clock)
        self._privacy = PrivacyPortabilityService(repo=repo)
        self._pipeline = AnalyticalPipelineOrchestrator(
            repo=repo, clock=clock, catalog=self._catalog, config=self._algo_cfg
        )

    # ------------------------------------------------------------------
    # Authentication (Telegram WebApp initData -> JWT)
    # ------------------------------------------------------------------

    def authenticate_telegram_webapp(self, init_data: str) -> dict[str, Any]:
        """Verify signed Telegram WebApp initData and issue athlete-scoped JWT."""
        try:
            identity = verify_telegram_webapp_init_data(
                init_data,
                self._cfg.bot_token,
                now_utc=self._clock.now_utc(),
            )
        except AuthError as exc:
            raise ApiError(401, str(exc)) from exc

        tg_hash = hash_telegram_user_id(identity.telegram_user_id, self._cfg.telegram_hash_salt)
        athlete_id = self._repo.get_athlete_id_by_telegram_hash(tg_hash)
        is_registered = athlete_id is not None
        if athlete_id is None:
            athlete_id = uuid4()
            self._repo.create_athlete(
                athlete_id=athlete_id,
                timezone="Europe/Moscow",
                created_at=self._clock.now_utc(),
                telegram_user_hash=tg_hash,
            )
        if hasattr(self._repo, "upsert_checkin_reminder"):
            self._repo.upsert_checkin_reminder(
                athlete_id,
                telegram_chat_id=identity.telegram_user_id,
                updated_at=self._clock.now_utc(),
            )

        token = issue_jwt(
            athlete_id=athlete_id,
            jwt_secret=self._cfg.jwt_secret,
            now_utc=self._clock.now_utc(),
            ttl_seconds=self._cfg.jwt_ttl_seconds,
        )
        return {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": self._cfg.jwt_ttl_seconds,
            "has_profile": is_registered and self._profiles.get_current_profile(athlete_id) is not None,
        }

    def require_athlete_id(self, authorization_header: str | None) -> UUID:
        """Extract and verify Bearer JWT, returning the authenticated athlete_id."""
        if not authorization_header or not authorization_header.lower().startswith("bearer "):
            raise ApiError(401, "требуется авторизация")
        token = authorization_header[7:].strip()
        try:
            claims = verify_jwt(token, self._cfg.jwt_secret, now_utc=self._clock.now_utc())
        except AuthError as exc:
            raise ApiError(401, str(exc)) from exc
        return claims.athlete_id

    def verify_telegram_webhook(self, secret_header: str | None) -> bool:
        if not verify_webhook_secret(secret_header, self._cfg.webhook_secret):
            raise ApiError(403, "неверный секретный токен вебхука")
        return True

    # ------------------------------------------------------------------
    # Profile
    # ------------------------------------------------------------------

    def upsert_profile(self, athlete_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
        tz = str(payload.get("timezone") or self._repo.get_athlete_timezone(athlete_id) or "UTC")
        try:
            sex = BiologicalSex(str(payload["sex"]))
            training_goal = TrainingGoal(str(payload["training_goal"]))
            nutrition_goal = NutritionGoal(str(payload["nutrition_goal"]))
            nutrition_mode = NutritionMode(str(payload.get("nutrition_mode", "full")))
            age_years = int(payload["age_years"])
            height_cm = float(payload["height_cm"])
            weight_kg = float(payload["weight_kg"])
            experience_months = int(payload["training_experience_months"])
            weekly_frequency = int(payload["weekly_frequency"])
            is_pregnant = bool(payload.get("is_pregnant", False))
            has_ed = bool(payload.get("has_eating_disorder_history", False))
        except (KeyError, ValueError, TypeError) as exc:
            raise ApiError(422, f"некорректные параметры профиля: {exc}") from exc

        existing_tz = self._repo.get_athlete_timezone(athlete_id)
        if existing_tz is None:
            profile = self._profiles.register_athlete(
                athlete_id=athlete_id,
                timezone=tz,
                age_years=age_years,
                sex=sex,
                height_cm=height_cm,
                weight_kg=weight_kg,
                training_experience_months=experience_months,
                training_goal=training_goal,
                nutrition_goal=nutrition_goal,
                nutrition_mode=nutrition_mode,
                weekly_frequency=weekly_frequency,
                is_pregnant=is_pregnant,
                has_eating_disorder_history=has_ed,
            )
        else:
            from engine.domain.models.observations import AthleteProfile

            profile = AthleteProfile(
                athlete_id=athlete_id,
                age_years=age_years,
                sex=sex,
                height_cm=height_cm,
                weight_kg=weight_kg,
                training_experience_months=experience_months,
                training_goal=training_goal,
                nutrition_goal=nutrition_goal,
                nutrition_mode=nutrition_mode,
                weekly_frequency=weekly_frequency,
                recorded_at=self._clock.now_utc(),
                is_pregnant=is_pregnant,
                has_eating_disorder_history=has_ed,
            )
            self._profiles.update_profile(profile)

        return {
            "status": "saved",
            "age_years": profile.age_years,
            "height_cm": profile.height_cm,
            "weight_kg": profile.weight_kg,
            "training_goal": profile.training_goal.value,
            "nutrition_goal": profile.nutrition_goal.value,
            "weekly_frequency": profile.weekly_frequency,
            "nutrition_mode": profile.nutrition_mode.value,
        }

    def patch_profile(self, athlete_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
        tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
        today = self._clock.today_local(tz)
        now = self._clock.now_utc()
        current = self._repo.get_latest_profile(athlete_id, today, now)
        if current is None:
            raise ApiError(404, "сначала заполните профиль через /start в боте")
        from engine.domain.models.observations import AthleteProfile

        try:
            updated = AthleteProfile(
                athlete_id=athlete_id,
                age_years=int(payload["age_years"]) if "age_years" in payload else current.age_years,
                sex=BiologicalSex(str(payload["sex"])) if "sex" in payload else current.sex,
                height_cm=float(payload["height_cm"]) if "height_cm" in payload else current.height_cm,
                weight_kg=float(payload["weight_kg"]) if "weight_kg" in payload else current.weight_kg,
                training_experience_months=(
                    int(payload["training_experience_months"])
                    if "training_experience_months" in payload
                    else current.training_experience_months
                ),
                training_goal=(
                    TrainingGoal(str(payload["training_goal"]))
                    if "training_goal" in payload
                    else current.training_goal
                ),
                nutrition_goal=(
                    NutritionGoal(str(payload["nutrition_goal"]))
                    if "nutrition_goal" in payload
                    else current.nutrition_goal
                ),
                nutrition_mode=(
                    NutritionMode(str(payload["nutrition_mode"]))
                    if "nutrition_mode" in payload
                    else current.nutrition_mode
                ),
                weekly_frequency=(
                    int(payload["weekly_frequency"])
                    if "weekly_frequency" in payload
                    else current.weekly_frequency
                ),
                recorded_at=now,
                is_pregnant=current.is_pregnant,
                has_eating_disorder_history=current.has_eating_disorder_history,
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise ApiError(422, f"некорректные параметры профиля: {exc}") from exc

        self._profiles.update_profile(updated)
        return {
            "status": "saved",
            "training_goal": updated.training_goal.value,
            "nutrition_goal": updated.nutrition_goal.value,
            "nutrition_mode": updated.nutrition_mode.value,
            "weekly_frequency": updated.weekly_frequency,
        }

    # ------------------------------------------------------------------
    # Data ingestion (Workouts, Nutrition, Recovery, REDs)
    # ------------------------------------------------------------------

    def log_workout_set(self, athlete_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
        tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
        today = self._clock.today_local(tz)
        now = self._clock.now_utc()

        raw_exercise = str(payload.get("exercise", "")).strip()
        ex_def = self._catalog.resolve(raw_exercise)
        if ex_def is None:
            raise ApiError(422, f"неизвестное упражнение: {raw_exercise}")

        try:
            weight_kg = float(payload["weight_kg"])
            reps = int(payload["reps"])
            rir_raw = payload.get("rir")
            rir = float(rir_raw) if rir_raw is not None else None
            sets_count = max(1, min(10, int(payload.get("sets_count", 1))))
            duration_min = float(payload.get("duration_min", 45.0))
        except (KeyError, ValueError, TypeError) as exc:
            raise ApiError(422, f"некорректные параметры подхода: {exc}") from exc

        session_id = uuid4()
        sets = tuple(
            WorkoutSetObs(
                set_id=uuid4(),
                session_id=session_id,
                athlete_id=athlete_id,
                obs_date=today,
                recorded_at=now,
                exercise_code=ex_def.code,
                set_order=i + 1,
                external_weight_kg=weight_kg,
                reps=reps,
                rir=rir,
                is_key_set=ex_def.is_anchor_eligible,
            )
            for i in range(sets_count)
        )
        session = WorkoutSessionObs(
            session_id=session_id,
            athlete_id=athlete_id,
            obs_date=today,
            recorded_at=now,
            duration_min=duration_min,
            sets=sets,
        )
        self._repo.save_workout_session(session)

        # Compute live e1RM ± sigma using ALG-002 (never fixed uncertainty)
        est = estimate_set_e1rm(
            effective_weight_kg=weight_kg,
            reps=reps,
            rir=rir,
            is_anchor=ex_def.is_anchor_eligible,
            config=self._algo_cfg,
        )
        e1rm_payload = (
            {
                "mean_kg": round(est.mean_kg * 2) / 2,
                "sigma_kg": max(0.5, round(est.sigma_kg * 2) / 2),
                "in_range": True,
            }
            if est is not None
            else {"mean_kg": None, "sigma_kg": None, "in_range": False}
        )

        return {
            "status": "saved",
            "exercise_name": ex_def.display_name_ru.lower(),
            "sets_logged": sets_count,
            "weight_kg": round(weight_kg, 1),
            "reps": reps,
            "rir": rir,
            "e1rm": e1rm_payload,
        }

    def repeat_last_workout(self, athlete_id: UUID) -> dict[str, Any]:
        tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
        today = self._clock.today_local(tz)
        now = self._clock.now_utc()
        sessions = self._repo.list_workout_sessions(athlete_id, today, now)
        if not sessions:
            raise ApiError(404, "нет сохранённых тренировок для повтора")

        prev = sessions[-1]
        new_session_id = uuid4()
        cloned_sets = tuple(
            WorkoutSetObs(
                set_id=uuid4(),
                session_id=new_session_id,
                athlete_id=athlete_id,
                obs_date=today,
                recorded_at=now,
                exercise_code=s.exercise_code,
                set_order=s.set_order,
                external_weight_kg=s.external_weight_kg,
                reps=s.reps,
                rir=s.rir,
                is_key_set=s.is_key_set,
            )
            for s in prev.sets
        )
        self._repo.save_workout_session(
            WorkoutSessionObs(
                session_id=new_session_id,
                athlete_id=athlete_id,
                obs_date=today,
                recorded_at=now,
                duration_min=prev.duration_min,
                sets=cloned_sets,
                srpe=prev.srpe,
            )
        )
        return {
            "status": "repeated",
            "source_date": prev.obs_date.isoformat(),
            "sets_copied": len(cloned_sets),
        }

    def log_nutrition_and_weight(self, athlete_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
        tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
        today = self._clock.today_local(tz)
        now = self._clock.now_utc()
        saved: dict[str, Any] = {"status": "saved", "obs_date": today.isoformat()}

        if payload.get("weight_kg") is not None:
            try:
                bw = float(payload["weight_kg"])
                bw_obs = DailyBodyweightObs(
                    athlete_id=athlete_id,
                    obs_date=today,
                    recorded_at=now,
                    weight_kg=bw,
                )
            except (ValueError, TypeError) as exc:
                raise ApiError(422, f"некорректный вес тела: {exc}") from exc
            self._repo.save_bodyweight(bw_obs)
            saved["weight_kg"] = round(bw, 1)

        if payload.get("calories_kcal") is not None:
            try:
                kcal = float(payload["calories_kcal"])
                protein = float(payload["protein_g"])
                fat = float(payload["fat_g"]) if payload.get("fat_g") is not None else None
                carbs = float(payload["carbs_g"]) if payload.get("carbs_g") is not None else None
                mode = NutritionMode.FULL if (fat is not None and carbs is not None) else NutritionMode.BASIC
                nutr_obs = DailyNutritionObs(
                    athlete_id=athlete_id,
                    obs_date=today,
                    recorded_at=now,
                    mode=mode,
                    calories_kcal=kcal,
                    protein_g=protein,
                    fat_g=fat,
                    carbs_g=carbs,
                )
            except (KeyError, ValueError, TypeError) as exc:
                raise ApiError(422, f"некорректные данные питания: {exc}") from exc
            self._repo.save_nutrition(nutr_obs)
            saved["calories_kcal"] = int(round(kcal))
            saved["protein_g"] = int(round(protein))
            if fat is not None:
                saved["fat_g"] = int(round(fat))
            if carbs is not None:
                saved["carbs_g"] = int(round(carbs))

        if "weight_kg" not in saved and "calories_kcal" not in saved:
            raise ApiError(422, "укажите вес тела или данные питания")
        return saved

    def log_recovery_checkin(self, athlete_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
        tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
        today = self._clock.today_local(tz)
        now = self._clock.now_utc()
        try:
            obs = DailyRecoverySubjectiveObs(
                athlete_id=athlete_id,
                obs_date=today,
                recorded_at=now,
                sleep_hours=(
                    float(payload["sleep_hours"]) if payload.get("sleep_hours") is not None else None
                ),
                sleep_quality=(
                    int(payload["sleep_quality"]) if payload.get("sleep_quality") is not None else None
                ),
                fatigue=int(payload["fatigue"]) if payload.get("fatigue") is not None else None,
                stress=int(payload["stress"]) if payload.get("stress") is not None else None,
                joint_pain=(
                    int(payload["joint_pain"]) if payload.get("joint_pain") is not None else None
                ),
                doms=int(payload["doms"]) if payload.get("doms") is not None else None,
                joint_pain_location=(
                    str(payload["joint_pain_location"]).strip().lower()
                    if payload.get("joint_pain_location")
                    else None
                ),
            )
        except (ValueError, TypeError) as exc:
            raise ApiError(422, f"некорректные данные чек-ина: {exc}") from exc

        self._repo.save_recovery(obs)
        return {
            "status": "saved",
            "obs_date": today.isoformat(),
            "sleep_quality": obs.sleep_quality,
            "fatigue": obs.fatigue,
            "stress": obs.stress,
            "joint_pain": obs.joint_pain,
        }

    def log_reds_screening(self, athlete_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
        tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
        today = self._clock.today_local(tz)
        now = self._clock.now_utc()
        answers = payload.get("answers")
        if not isinstance(answers, dict):
            raise ApiError(422, "требуется словарь ответов скрининга REDs")
        positive_flags = sum(1 for v in answers.values() if bool(v))
        obs = REDsScreeningObs(
            screening_id=uuid4(),
            athlete_id=athlete_id,
            obs_date=today,
            recorded_at=now,
            positive_flags_count=positive_flags,
        )
        self._repo.save_reds_screening(obs, dict(answers))
        return {
            "status": "saved",
            "obs_date": today.isoformat(),
            "positive_flags_count": positive_flags,
        }

    # ------------------------------------------------------------------
    # Dashboard (DEC-09 safe payload for all 5 Mini App tabs)
    # ------------------------------------------------------------------

    def get_dashboard(
        self,
        athlete_id: UUID,
        *,
        current_calorie_target_kcal: float | None = None,
        current_protein_target_g: float | None = None,
    ) -> dict[str, Any]:
        tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
        today = self._clock.today_local(tz)
        now = self._clock.now_utc()
        profile = self._repo.get_latest_profile(athlete_id, today, now)
        if profile is None:
            return {
                "has_profile": False,
                "as_of_date": today.isoformat(),
                "mode_label": "накопление базовых данных",
                "safety_restricted": False,
            }

        sessions = self._repo.list_workout_sessions(athlete_id, today, now)
        anchor_codes = sorted(
            {
                s.exercise_code
                for sess in sessions
                for s in sess.sets
                if s.is_key_set
            }
        )
        first_date = min((sess.obs_date for sess in sessions), default=today)
        anchor_configs = tuple(
            AnchorSeriesConfig(
                exercise_code=code,
                anchor_series_epoch=uuid4(),
                epoch_started_on=first_date,
            )
            for code in anchor_codes[:12]
        )

        # Run analytical pipeline for current snapshot
        res = self._pipeline.run(
            PipelineRequest(
                athlete_id=athlete_id,
                as_of_date=today,
                input_cutoff_ts=now,
                anchor_configs=anchor_configs,
                current_calorie_target_kcal=current_calorie_target_kcal,
                current_protein_target_g=current_protein_target_g,
            )
        )

        modes = res.operational_modes
        safety_restricted = is_safety_restricted(
            modes.training_mode.value, modes.nutrition_mode.value
        )

        # Bodyweight series (raw points, gaps NOT interpolated)
        bodyweights = self._repo.list_bodyweights(athlete_id, today, now)
        bw_points = [
            {
                "date": b.obs_date.isoformat(),
                "weight_kg": round(b.weight_kg, 1),
            }
            for b in bodyweights[-28:]
            if b.qc_status not in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}
        ]

        energy = res.nutrition_eval.energy_balance
        tdee_sigma = math.sqrt(max(0.0, energy.p_ee))
        tdee_display = int(round(energy.apparent_tdee_kcal / 10.0) * 10)
        tdee_sigma_display = max(10, int(round(tdee_sigma / 10.0) * 10))

        # Weekly change rate (%) consistent across summary, chart, and proposals
        weekly_rate_pct = 0.0
        if energy.weight_kg_mean > 0:
            weekly_rate_pct = round(
                ((energy.forecast_w_14d_kg - energy.weight_kg_mean) / 2.0)
                / energy.weight_kg_mean
                * 100.0,
                1,
            )

        # Recovery channels (always independent — BR-002: no composite readiness score)
        recovery_rows = []
        for ch in res.recovery_state.channels:
            css_tone, label = format_recovery_zone(ch.zone.value)
            recovery_rows.append(
                {
                    "channel": format_channel_name(ch.channel_name),
                    "today": ch.acute_value,
                    "mean_7d": round(ch.chronic_7d_mean, 1) if ch.chronic_7d_mean is not None else None,
                    "status_tone": css_tone,
                    "status_label": label,
                }
            )

        # Proposals formatted strictly per DEC-09 (no internal rule_id / proposal_id in visible text)
        recs = self._repo.list_recommendations(athlete_id)
        pending_proposals = []
        for r in recs[:10]:
            if r["user_status"] not in {"pending", "auto_applied"}:
                continue
            blocked = is_action_blocked_by_safety(
                str(r["action_code"]),
                str(r["rule_id"]),
                modes.training_mode.value,
                modes.nutrition_mode.value,
            )
            pending_proposals.append(
                {
                    "ref": str(r["proposal_id"]),
                    "title": format_rule_title(str(r["rule_id"])),
                    "confidence_label": format_confidence(str(r["confidence"])),
                    "action_text": sanitize_user_text(str(r["what_changed"])),
                    "evidence_text": sanitize_user_text(str(r["why_signals"])),
                    "caveat_text": sanitize_user_text(str(r["next_review_condition"])),
                    "requires_confirmation": bool(r["requires_user_confirmation"]),
                    "blocked_by_safety": blocked,
                    "status": str(r["user_status"]),
                }
            )

        # Verification audit history
        verifications = self._repo.list_decision_verifications(athlete_id)
        history_items = [
            {
                "verified_on": str(v["verified_on"]),
                "horizon_days": int(v["horizon_days"]),
                "status_label": format_verification_status(str(v["outcome_status"])),
                "notes": str(v["notes"] or "").lower(),
            }
            for v in verifications[:20]
        ]

        # Build per-anchor chronological e1RM history & last logged weight/reps per exercise
        anchor_daily_best: dict[str, dict[str, tuple[float, float]]] = {}
        last_by_exercise: dict[str, dict[str, Any]] = {}
        for sess in sessions:
            for s in sess.sets:
                last_by_exercise[s.exercise_code] = {
                    "weight_kg": round(s.external_weight_kg, 1),
                    "reps": s.reps,
                    "rir": s.rir,
                }
                if s.is_key_set and s.qc_status not in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}:
                    est = estimate_set_e1rm(
                        effective_weight_kg=s.external_weight_kg,
                        reps=s.reps,
                        rir=s.rir,
                        is_anchor=True,
                        config=self._algo_cfg,
                    )
                    if est is not None:
                        d_iso = sess.obs_date.isoformat()
                        per_ex = anchor_daily_best.setdefault(s.exercise_code, {})
                        prev = per_ex.get(d_iso)
                        if prev is None or est.mean_kg > prev[0]:
                            per_ex[d_iso] = (round(est.mean_kg * 2) / 2, max(0.5, round(est.sigma_kg * 2) / 2))

        # Anchor strength summary & weekly muscle volume
        anchors_out = []
        for a in res.strength_state.anchors:
            ex_def = self._catalog.get(a.exercise_code)
            pts_map = anchor_daily_best.get(a.exercise_code, {})
            pts_list = [
                {"date": d_iso, "e1rm_kg": vals[0], "sigma_kg": vals[1]}
                for d_iso, vals in sorted(pts_map.items())[-20:]
            ]
            anchors_out.append(
                {
                    "exercise_code": a.exercise_code,
                    "exercise_name": (ex_def.display_name_ru if ex_def else a.exercise_code).lower(),
                    "e1rm_kg": round(a.e1rm_kg * 2) / 2 if a.e1rm_kg is not None else None,
                    "sigma_kg": max(0.5, round(a.e1rm_sigma_kg * 2) / 2) if a.e1rm_sigma_kg is not None else None,
                    "slope_pct_per_week": (
                        round(a.theil_sen_slope_pct_per_week, 1)
                        if a.theil_sen_slope_pct_per_week is not None
                        else None
                    ),
                    "points": pts_list,
                }
            )

        weekly_volume = [
            {"muscle": format_muscle_name(m), "sets": round(v * 2) / 2}
            for m, v in sorted(res.strength_state.weekly_muscle_volume)
        ]

        # Today's logged sets
        today_sets = []
        for sess in sessions:
            if sess.obs_date == today:
                for s in sess.sets:
                    ex_def = self._catalog.get(s.exercise_code)
                    today_sets.append(
                        {
                            "set_id": str(s.set_id),
                            "exercise_code": s.exercise_code,
                            "exercise_name": (ex_def.display_name_ru if ex_def else s.exercise_code).lower(),
                            "weight_kg": round(s.external_weight_kg, 1),
                            "reps": s.reps,
                            "rir": s.rir,
                        }
                    )

        # Exercises list for selector
        exercises_catalog = [
            {
                "code": ex.code,
                "name": ex.display_name_ru.lower(),
                "is_anchor": ex.is_anchor_eligible,
            }
            for ex in self._catalog.all_exercises()
        ]

        return {
            "has_profile": True,
            "as_of_date": today.isoformat(),
            "mode_label": format_training_mode(modes.training_mode.value),
            "nutrition_mode_label": format_nutrition_mode(modes.nutrition_mode.value),
            "safety_restricted": safety_restricted,
            "profile": {
                "training_goal": profile.training_goal.value,
                "nutrition_goal": profile.nutrition_goal.value,
                "nutrition_mode": profile.nutrition_mode.value,
                "weekly_frequency": profile.weekly_frequency,
                "age_years": profile.age_years,
                "height_cm": profile.height_cm,
                "weight_kg": profile.weight_kg,
                "training_experience_months": profile.training_experience_months,
            },
            "summary": {
                "weight_kg": round(energy.weight_kg_mean, 1),
                "weekly_rate_pct": weekly_rate_pct,
                "tdee_kcal": tdee_display,
                "tdee_sigma_kcal": tdee_sigma_display,
                "forecast_14d_kg": round(energy.forecast_w_14d_kg, 1),
                "forecast_28d_kg": round(energy.forecast_w_28d_kg, 1),
                "calorie_floor_kcal": int(round(res.nutrition_eval.floors.min_calories_kcal / 10.0) * 10),
                "protein_floor_g": int(round(res.nutrition_eval.floors.min_protein_g)),
                "fat_floor_g": (
                    int(round(res.nutrition_eval.floors.min_fat_g))
                    if res.nutrition_eval.floors.min_fat_g is not None
                    else None
                ),
            },
            "charts": {
                "bodyweight_points": bw_points,
                "forecast": {
                    "today_date": today.isoformat(),
                    "today_kg": round(energy.weight_kg_mean, 1),
                    "d14_date": (today + timedelta(days=14)).isoformat(),
                    "d14_kg": round(energy.forecast_w_14d_kg, 1),
                    "d28_date": (today + timedelta(days=28)).isoformat(),
                    "d28_kg": round(energy.forecast_w_28d_kg, 1),
                },
            },
            "workout": {
                "anchors": anchors_out,
                "today_sets": today_sets,
                "weekly_volume": weekly_volume,
                "exercises": exercises_catalog,
                "last_by_exercise": last_by_exercise,
                "program": (
                    self._repo.get_training_program(athlete_id)
                    if hasattr(self._repo, "get_training_program")
                    else None
                ),
            },
            "recovery": {
                "channels": recovery_rows,
                "reminder": {
                    "enabled": bool(
                        self._repo.get_checkin_reminder(athlete_id)["enabled"]
                        if hasattr(self._repo, "get_checkin_reminder")
                        else False
                    ),
                    "reminder_time": str(
                        self._repo.get_checkin_reminder(athlete_id)["reminder_time"]
                        if hasattr(self._repo, "get_checkin_reminder")
                        else "08:30"
                    ),
                    "timezone": tz,
                },
            },
            "proposals": pending_proposals,
            "history": history_items,
        }

    # ------------------------------------------------------------------
    # Confirmations & Privacy (Export JSON/CSV, Hard Delete)
    # ------------------------------------------------------------------

    def decide_proposal(self, athlete_id: UUID, proposal_id: UUID, accept: bool) -> dict[str, Any]:
        # Enforce safety lock if accepting a restricted action
        if accept:
            recs = self._repo.list_recommendations(athlete_id)
            match = next((r for r in recs if str(r["proposal_id"]) == str(proposal_id)), None)
            if match is None:
                raise ApiError(404, "рекомендация не найдена")
            tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
            today = self._clock.today_local(tz)
            now = self._clock.now_utc()
            profile = self._repo.get_latest_profile(athlete_id, today, now)
            if profile is not None:
                res = self._pipeline.run(
                    PipelineRequest(athlete_id=athlete_id, as_of_date=today, input_cutoff_ts=now)
                )
                if is_action_blocked_by_safety(
                    str(match["action_code"]),
                    str(match["rule_id"]),
                    res.operational_modes.training_mode.value,
                    res.operational_modes.nutrition_mode.value,
                ):
                    raise ApiError(
                        409,
                        "действие заблокировано ограничением безопасности",
                    )

        outcome = self._confirmations.decide_proposal(athlete_id, proposal_id, accept)
        if not outcome.updated:
            raise ApiError(404, "рекомендация не найдена")
        return {"status": "принято" if accept else "отклонено", "updated": True}

    def resolve_outlier(
        self,
        athlete_id: UUID,
        table_name: str,
        obs_id: UUID,
        confirm_as_real: bool,
    ) -> dict[str, Any]:
        try:
            updated = self._confirmations.resolve_quarantined_observation(
                athlete_id=athlete_id,
                table_name=table_name,
                obs_id=obs_id,
                confirm_as_real=confirm_as_real,
            )
        except ValueError as exc:
            raise ApiError(422, str(exc)) from exc
        if not updated:
            raise ApiError(404, "запись не найдена")
        return {
            "status": (
                "подтверждено и учтено в расчёте" if confirm_as_real else "исключено как опечатка"
            ),
            "updated": True,
        }

    def export_json(self, athlete_id: UUID) -> str:
        return self._privacy.export_json(athlete_id)

    def export_csv_tables(self, athlete_id: UUID) -> dict[str, str]:
        return self._privacy.export_csv_tables(athlete_id)

    def generate_training_program(self, athlete_id: UUID) -> dict[str, Any]:
        tz = self._repo.get_athlete_timezone(athlete_id) or "UTC"
        today = self._clock.today_local(tz)
        now = self._clock.now_utc()
        profile = self._repo.get_latest_profile(athlete_id, today, now)
        if profile is None:
            raise ApiError(422, "сначала заполните профиль через /start в боте")
        program = generate_training_program(profile=profile, catalog=self._catalog).to_dict()
        if hasattr(self._repo, "save_training_program"):
            self._repo.save_training_program(athlete_id, program, now)
        return {"status": "generated", "program": program}

    def save_training_program(self, athlete_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
        now = self._clock.now_utc()
        title = str(payload.get("title", "")).strip().lower() or "моя программа тренировок"
        split_type = str(payload.get("split_type", "custom")).strip() or "custom"
        raw_days = payload.get("days")
        if not isinstance(raw_days, list) or len(raw_days) == 0 or len(raw_days) > 7:
            raise ApiError(422, "в программе должно быть от 1 до 7 тренировочных дней")

        clean_days: list[dict[str, Any]] = []
        for idx, raw_day in enumerate(raw_days, start=1):
            if not isinstance(raw_day, dict):
                raise ApiError(422, "некорректный формат дня программы")
            day_title = str(raw_day.get("title", f"день {idx}")).strip().lower() or f"день {idx}"
            raw_exercises = raw_day.get("exercises")
            if not isinstance(raw_exercises, list) or len(raw_exercises) == 0:
                raise ApiError(422, f"добавьте хотя бы одно упражнение в «{day_title}»")
            clean_ex: list[dict[str, Any]] = []
            for raw_item in raw_exercises:
                if not isinstance(raw_item, dict):
                    raise ApiError(422, "некорректный формат упражнения")
                code = str(raw_item.get("exercise_code", "")).strip()
                ex_def = self._catalog.resolve(code) or self._catalog.get(code)
                if ex_def is None:
                    raise ApiError(422, f"неизвестное упражнение: {code}")
                try:
                    sets_n = int(raw_item.get("sets", 3))
                    rir_val = float(raw_item.get("rir", 2.0))
                except (TypeError, ValueError) as exc:
                    raise ApiError(422, f"некорректные подходы или RIR: {exc}") from exc
                if not (1 <= sets_n <= 12):
                    raise ApiError(422, "количество подходов должно быть от 1 до 12")
                if not (0.0 <= rir_val <= 6.0):
                    raise ApiError(422, "RIR должен быть от 0 до 6")
                reps_str = str(raw_item.get("reps", "8-10")).strip() or "8-10"
                clean_ex.append(
                    {
                        "exercise_code": ex_def.code,
                        "exercise_name": ex_def.display_name_ru.lower(),
                        "sets": sets_n,
                        "reps": reps_str[:16],
                        "rir": round(rir_val, 1),
                    }
                )
            clean_days.append({"day_index": idx, "title": day_title, "exercises": clean_ex})

        program = {"title": title, "split_type": split_type, "days": clean_days}
        if hasattr(self._repo, "save_training_program"):
            self._repo.save_training_program(athlete_id, program, now)
        return {"status": "saved", "program": program}

    def update_checkin_reminder(self, athlete_id: UUID, payload: dict[str, Any]) -> dict[str, Any]:
        if not hasattr(self._repo, "upsert_checkin_reminder"):
            raise ApiError(501, "напоминания не поддерживаются")
        enabled = bool(payload.get("enabled", False))
        raw_time = str(payload.get("reminder_time", "08:30")).strip()
        parts = raw_time.split(":")
        if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            raise ApiError(422, "укажите время в формате ЧЧ:ММ (например, 08:30)")
        hh, mm = int(parts[0]), int(parts[1])
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ApiError(422, "некорректное время (часы 00–23, минуты 00–59)")
        norm_time = f"{hh:02d}:{mm:02d}"

        tz = self._repo.get_athlete_timezone(athlete_id) or "Europe/Moscow"
        raw_tz = payload.get("timezone")
        if raw_tz is not None and str(raw_tz).strip():
            candidate_tz = str(raw_tz).strip()
            try:
                ZoneInfo(candidate_tz)
            except Exception as exc:
                raise ApiError(422, f"неизвестный часовой пояс: {candidate_tz}") from exc
            tz = candidate_tz
            if hasattr(self._repo, "update_athlete_timezone"):
                self._repo.update_athlete_timezone(athlete_id, tz)

        saved = self._repo.upsert_checkin_reminder(
            athlete_id,
            enabled=enabled,
            reminder_time=norm_time,
            updated_at=self._clock.now_utc(),
        )
        return {
            "status": "saved",
            "enabled": bool(saved["enabled"]),
            "reminder_time": str(saved["reminder_time"]),
            "timezone": tz,
        }

    def delete_workout_set(self, athlete_id: UUID, set_id: UUID) -> dict[str, Any]:
        if not hasattr(self._repo, "delete_workout_set"):
            raise ApiError(501, "удаление подхода не поддерживается")
        deleted = self._repo.delete_workout_set(athlete_id, set_id)
        if not deleted:
            raise ApiError(404, "подход не найден")
        return {"status": "deleted", "deleted": True}

    def hard_delete_account(self, athlete_id: UUID) -> dict[str, Any]:
        deleted = self._privacy.hard_delete(athlete_id)
        if not deleted:
            raise ApiError(404, "профиль не найден")
        return {"status": "профиль и все данные безвозвратно удалены", "deleted": True}
