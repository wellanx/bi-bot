"""Expanding-Window Backtesting Harness (Gate 8B, T-07.7).

Covers AC-003 (28-day weight forecast MAE <= 0.45 kg and >= 25% better than static Mifflin x PAL),
AC-004 (false reactive deload rate < 15%), and TR-02 (strict expanding-window zero lookahead).
"""

from __future__ import annotations

import math
import random
import sqlite3
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from engine.application.pipeline import AnalyticalPipelineOrchestrator, PipelineRequest
from engine.application.ports import FixedClock
from engine.domain.catalog import load_canonical_catalog
from engine.domain.config import AlgorithmVersionSet, build_default_v1_0_0
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    DailyBodyweightObs,
    DailyNutritionObs,
    DailyRecoverySubjectiveObs,
    NutritionGoal,
    NutritionMode,
    TrainingGoal,
    WorkoutSessionObs,
    WorkoutSetObs,
    calculate_rmr_mifflin_st_jeor,
)
from engine.domain.models.state import DecisionRuleID
from engine.domain.services.strength_state import AnchorSeriesConfig
from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import AEADCipher, KeyRing

KCAL_PER_KG = 7700.0


@dataclass(frozen=True, slots=True)
class AnonymizedDiary:
    """Anonymized longitudinal athlete diary for expanding-window backtesting."""

    diary_id: str
    profile: AthleteProfile
    start_date: date
    bodyweights: tuple[DailyBodyweightObs, ...]
    nutrition: tuple[DailyNutritionObs, ...]
    recovery: tuple[DailyRecoverySubjectiveObs, ...]
    sessions: tuple[WorkoutSessionObs, ...]
    anchor_config: AnchorSeriesConfig
    has_true_overreaching: bool = False


@dataclass(frozen=True, slots=True)
class Gate8BSummary:
    """Aggregated Gate 8B expanding-window backtest metrics."""

    n_diaries: int
    n_forecast_points: int
    kalman_mae_28d_kg: float
    static_mae_28d_kg: float
    improvement_vs_static_pct: float
    false_deload_rate_pct: float
    lookahead_violations: int
    passed: bool


def generate_benchmark_diaries(
    n_diaries: int = 24,
    horizon_days: int = 91,
    seed: int = 2026,
) -> list[AnonymizedDiary]:
    """Generate anonymized synthetic benchmark diaries (no PII) for Gate 8B verification."""
    rng = random.Random(seed)
    start = date(2026, 1, 1)
    diaries: list[AnonymizedDiary] = []

    for idx in range(n_diaries):
        aid = uuid4()
        sex = BiologicalSex.MALE if idx % 2 == 0 else BiologicalSex.FEMALE
        age = rng.randint(22, 42)
        height = rng.uniform(168.0, 188.0) if sex == BiologicalSex.MALE else rng.uniform(158.0, 174.0)
        w0 = rng.uniform(72.0, 92.0) if sex == BiologicalSex.MALE else rng.uniform(56.0, 72.0)
        goal = (NutritionGoal.FAT_LOSS, NutritionGoal.MAINTENANCE_RECOMP, NutritionGoal.MUSCLE_GAIN)[idx % 3]
        t0 = datetime(start.year, start.month, start.day, 8, 0, tzinfo=UTC)

        profile = AthleteProfile(
            athlete_id=aid,
            age_years=age,
            sex=sex,
            height_cm=round(height, 1),
            weight_kg=round(w0, 1),
            training_experience_months=24,
            training_goal=TrainingGoal.POWERBUILDING,
            nutrition_goal=goal,
            nutrition_mode=NutritionMode.FULL,
            weekly_frequency=3,
            recorded_at=t0,
        )

        rmr = calculate_rmr_mifflin_st_jeor(weight_kg=w0, height_cm=height, age_years=age, sex=sex)
        static_tdee = rmr * 1.55
        # True TDEE differs systematically from static Mifflin x 1.55 by ±200..320 kcal
        bias_sign = 1.0 if idx % 2 == 0 else -1.0
        true_tdee = static_tdee + bias_sign * rng.uniform(220.0, 320.0)
        delta_target = -350.0 if goal == NutritionGoal.FAT_LOSS else (200.0 if goal == NutritionGoal.MUSCLE_GAIN else 0.0)
        daily_intake_base = max(1450.0, true_tdee + delta_target)

        w_true = w0
        bws: list[DailyBodyweightObs] = []
        nutrs: list[DailyNutritionObs] = []
        recs: list[DailyRecoverySubjectiveObs] = []
        sessions: list[WorkoutSessionObs] = []

        for day in range(horizon_days):
            d = start + timedelta(days=day)
            ts = datetime(d.year, d.month, d.day, 8, 30, tzinfo=UTC)
            intake = max(1200.0, daily_intake_base + rng.gauss(0.0, 60.0))
            w_true = max(45.0, w_true + (intake - true_tdee) / KCAL_PER_KG)
            w_obs = max(45.0, w_true + rng.gauss(0.0, 0.25))

            # Realistic ~10% missing bodyweight days (no interpolation)
            if day < 7 or rng.random() > 0.10:
                bws.append(DailyBodyweightObs(aid, d, ts, round(w_obs, 2)))
            nutrs.append(
                DailyNutritionObs(
                    aid, d, ts, NutritionMode.FULL, round(intake, 1), round(w0 * 2.0, 1), 65.0, 220.0
                )
            )
            recs.append(
                DailyRecoverySubjectiveObs(
                    aid,
                    d,
                    ts,
                    sleep_hours=round(rng.uniform(7.0, 8.2), 1),
                    sleep_quality=4,
                    fatigue=4 if rng.random() > 0.15 else 3,
                    stress=4,
                    joint_pain=0,
                    doms=4,
                )
            )
            if day % 3 == 0:
                sid = uuid4()
                load = 80.0 + 0.15 * day if sex == BiologicalSex.MALE else 50.0 + 0.10 * day
                sessions.append(
                    WorkoutSessionObs(
                        sid,
                        aid,
                        d,
                        ts,
                        55.0,
                        (
                            WorkoutSetObs(
                                uuid4(), sid, aid, d, ts, "barbell_bench_press", 1, round(load, 2), 5, 1.5, True
                            ),
                        ),
                        srpe=7.5,
                    )
                )

        diaries.append(
            AnonymizedDiary(
                diary_id=f"bench_{idx + 1:03d}",
                profile=profile,
                start_date=start,
                bodyweights=tuple(bws),
                nutrition=tuple(nutrs),
                recovery=tuple(recs),
                sessions=tuple(sessions),
                anchor_config=AnchorSeriesConfig("barbell_bench_press", uuid4(), epoch_started_on=start),
                has_true_overreaching=False,
            )
        )
    return diaries


def run_expanding_window_backtest(
    diaries: Sequence[AnonymizedDiary],
    eval_offsets: tuple[int, ...] = (35, 49, 62),
    config: AlgorithmVersionSet | None = None,
) -> Gate8BSummary:
    """Run strict expanding-window backtesting through real repository + Pipeline Orchestrator."""
    cfg = config or build_default_v1_0_0()
    catalog = load_canonical_catalog()
    cipher = AEADCipher(KeyRing("v1", {"v1": b"\x77" * 32}))

    kalman_abs_errors: list[float] = []
    static_abs_errors: list[float] = []
    non_overreaching_evals = 0
    false_deloads = 0
    lookahead_violations = 0

    for diary in diaries:
        conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(conn)
        seed_catalog_and_versions_dbapi(conn, catalog=catalog, algo_version=cfg)
        repo = SQLiteDataRepository(conn, cipher)

        aid = diary.profile.athlete_id
        repo.create_athlete(aid, "UTC", diary.profile.recorded_at)
        repo.save_profile(diary.profile, diary.start_date)
        for bw in diary.bodyweights:
            repo.save_bodyweight(bw)
        for nu in diary.nutrition:
            repo.save_nutrition(nu)
        for rc in diary.recovery:
            repo.save_recovery(rc)
        for ss in diary.sessions:
            repo.save_workout_session(ss)

        bw_by_date = {b.obs_date: b.weight_kg for b in diary.bodyweights}
        nutr_by_date = {n.obs_date: n.calories_kcal for n in diary.nutrition}
        rmr = calculate_rmr_mifflin_st_jeor(
            weight_kg=diary.profile.weight_kg,
            height_cm=diary.profile.height_cm,
            age_years=diary.profile.age_years,
            sex=diary.profile.sex,
        )
        static_tdee = rmr * 1.55

        for offset in eval_offsets:
            as_of = diary.start_date + timedelta(days=offset)
            target_28d = as_of + timedelta(days=28)

            # Future observed weight around t+28 (median over [t+26, t+30] to dampen daily water noise)
            future_window = [
                bw_by_date[target_28d + timedelta(days=d_off)]
                for d_off in range(-2, 3)
                if (target_28d + timedelta(days=d_off)) in bw_by_date
            ]
            if not future_window:
                continue
            actual_w_28d = statistics.median(future_window)

            cutoff = datetime(as_of.year, as_of.month, as_of.day, 23, 59, tzinfo=UTC)
            orch = AnalyticalPipelineOrchestrator(repo, FixedClock(cutoff), catalog=catalog, config=cfg)
            res = orch.run(
                PipelineRequest(
                    athlete_id=aid,
                    as_of_date=as_of,
                    input_cutoff_ts=cutoff,
                    is_replay=False,
                    anchor_configs=(diary.anchor_config,),
                )
            )

            # Verify TR-02 zero lookahead invariant
            visible_bws = repo.list_bodyweights(aid, as_of, cutoff)
            if any(b.obs_date > as_of or b.recorded_at > cutoff for b in visible_bws):
                lookahead_violations += 1

            eb = res.nutrition_eval.energy_balance
            kalman_pred = eb.forecast_w_28d_kg
            # Static Mifflin x PAL 28-day forecast using recent 14d mean intake
            recent_intakes = [
                nutr_by_date[as_of - timedelta(days=k)]
                for k in range(14)
                if (as_of - timedelta(days=k)) in nutr_by_date
            ]
            mean_intake = statistics.mean(recent_intakes) if recent_intakes else static_tdee
            static_pred = eb.weight_kg_mean + 28.0 * (mean_intake - static_tdee) / KCAL_PER_KG

            if math.isfinite(kalman_pred) and math.isfinite(static_pred):
                kalman_abs_errors.append(abs(kalman_pred - actual_w_28d))
                static_abs_errors.append(abs(static_pred - actual_w_28d))

            if not diary.has_true_overreaching:
                non_overreaching_evals += 1
                if any(p.rule_id == DecisionRuleID.D6 for p in res.proposals):
                    false_deloads += 1

        conn.close()

    n_pts = len(kalman_abs_errors)
    kalman_mae = statistics.mean(kalman_abs_errors) if n_pts else float("inf")
    static_mae = statistics.mean(static_abs_errors) if n_pts else float("inf")
    impr_pct = ((static_mae - kalman_mae) / static_mae * 100.0) if static_mae > 0 else 0.0
    false_deload_pct = (
        (false_deloads / non_overreaching_evals) * 100.0 if non_overreaching_evals > 0 else 0.0
    )

    passed = (
        n_pts > 0
        and kalman_mae <= 0.45
        and impr_pct >= 25.0
        and false_deload_pct < 15.0
        and lookahead_violations == 0
    )
    return Gate8BSummary(
        n_diaries=len(diaries),
        n_forecast_points=n_pts,
        kalman_mae_28d_kg=round(kalman_mae, 4),
        static_mae_28d_kg=round(static_mae, 4),
        improvement_vs_static_pct=round(impr_pct, 2),
        false_deload_rate_pct=round(false_deload_pct, 2),
        lookahead_violations=lookahead_violations,
        passed=passed,
    )


def render_gate_8b_markdown(summary: Gate8BSummary) -> str:
    """Render reproducible Gate 8B Markdown report."""
    status = "PASS" if summary.passed else "FAIL"
    return "\n".join(
        [
            "# Gate 8B — Expanding-Window Backtesting Report (`T-07.7`)",
            "",
            f"- **Status:** **{status}**",
            f"- **Anonymized diaries evaluated:** `{summary.n_diaries}` (`{summary.n_forecast_points}` expanding-window 28-day forecast points)",
            f"- **Kalman 28d Weight Forecast MAE (`AC-003` target <= 0.45 kg):** `{summary.kalman_mae_28d_kg:.4f} kg`",
            f"- **Static Mifflin × PAL 28d Weight Forecast MAE:** `{summary.static_mae_28d_kg:.4f} kg`",
            f"- **Improvement vs Static (`AC-003` target >= 25%):** `{summary.improvement_vs_static_pct:.2f}%`",
            f"- **False Reactive Deload Rate (`AC-004` target < 15%):** `{summary.false_deload_rate_pct:.2f}%`",
            f"- **Lookahead Violations (`TR-02` target == 0):** `{summary.lookahead_violations}`",
            "",
            "## Methodological Note",
            "This report is generated by the expanding-window harness (`validation/backtest_8b.py`) on anonymized synthetic benchmark diaries (`seed=2026`). "
            "It verifies strict causal isolation (`obs_date <= as_of_date AND recorded_at <= input_cutoff_ts`), forecast calibration, and false-deload bounds, "
            "and is ready to ingest real anonymized athlete diaries without code changes. Synthetic benchmark results do not prove physiological efficacy on real athletes.",
            "",
        ]
    )
