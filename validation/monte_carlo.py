"""Gate 6A Monte Carlo simulator (>= 1,000 synthetic profiles, Scenarios A & B) (T-06.1).

Covers AC-001, AC-002, AC-006, NFR-004.
Note: Synthetic validation verifies mathematical invariants, uncertainty calibration, and
safety guardrails; it does NOT claim proof of real-world physiological efficacy.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from engine.domain.config import AlgorithmVersionSet, build_default_v1_0_0
from engine.domain.decisions.guardrails import (
    apply_guardrail_vetos,
    evaluate_guardrails_and_modes,
)
from engine.domain.decisions.nutrition_rules import evaluate_d8_nutrition_adjustment
from engine.domain.math.kalman_energy import (
    init_kalman_state,
    kalman_daily_step,
    to_energy_balance_state,
)
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    NutritionGoal,
    NutritionMode,
    REDsScreeningObs,
    TrainingGoal,
    calculate_rmr_mifflin_st_jeor,
)
from engine.domain.models.state import (
    DataQualityState,
    NutritionOperationalMode,
    RecoveryDomainState,
)
from engine.domain.services.nutrition_engine import (
    NutritionEvaluationResult,
    compute_nutrition_floors,
)
from validation.baselines import ewma_tdee_series, static_mifflin_pal_tdee
from validation.metrics import ci_coverage, jitter, mae, mean_gaussian_crps, rmse


@dataclass(frozen=True, slots=True)
class MonteCarloGate6AReport:
    """Aggregated Gate 6A Monte Carlo validation metrics across Scenarios A and B."""

    n_profiles: int
    scenario_a_profiles: int
    scenario_b_profiles: int
    horizon_days: int
    seed: int
    kalman_mae_kcal: float
    kalman_rmse_kcal: float
    kalman_crps_kcal: float
    kalman_ci95_coverage: float
    kalman_mean_jitter_kcal: float
    ewma_mae_kcal: float
    ewma_rmse_kcal: float
    ewma_mean_jitter_kcal: float
    static_mae_kcal: float
    static_rmse_kcal: float
    safety_violations: int
    br008_floor_violations: int
    nan_or_inf_count: int
    gate_6a_ac001_passed: bool
    gate_6a_ac002_passed: bool
    gate_6a_ac006_jitter_passed: bool

    @property
    def all_gates_passed(self) -> bool:
        return (
            self.gate_6a_ac001_passed
            and self.gate_6a_ac002_passed
            and self.gate_6a_ac006_jitter_passed
            and self.nan_or_inf_count == 0
        )


def run_monte_carlo_gate_6a(
    n_profiles: int = 1000,
    horizon_days: int = 84,
    seed: int = 42,
    config: AlgorithmVersionSet | None = None,
) -> MonteCarloGate6AReport:
    """Run deterministic Monte Carlo simulation for Scenarios A (normal/noisy) and B (underreporting/safety)."""
    if n_profiles < 20:
        raise ValueError("n_profiles must be >= 20")
    if horizon_days < 42:
        raise ValueError("horizon_days must be >= 42")

    cfg = config or build_default_v1_0_0()
    rng = random.Random(seed)
    rho_eff = cfg.val("alg006.rho_eff_mvp_kcal_per_kg")
    start_date = date(2026, 1, 1)

    scenario_a_count = int(round(n_profiles * 0.75))
    scenario_b_count = n_profiles - scenario_a_count

    true_tdee_eval: list[float] = []
    kf_mean_eval: list[float] = []
    kf_sigma_eval: list[float] = []
    ewma_eval: list[float] = []
    static_eval: list[float] = []

    kf_jitters: list[float] = []
    ewma_jitters: list[float] = []

    safety_violations = 0
    br008_floor_violations = 0
    nan_or_inf_count = 0

    for idx in range(n_profiles):
        is_scenario_b = idx >= scenario_a_count
        sex = BiologicalSex.MALE if rng.random() < 0.55 else BiologicalSex.FEMALE
        age = rng.randint(18, 55)
        height_cm = rng.uniform(165.0, 192.0) if sex == BiologicalSex.MALE else rng.uniform(155.0, 178.0)
        weight_kg = rng.uniform(65.0, 105.0) if sex == BiologicalSex.MALE else rng.uniform(52.0, 82.0)

        # In Scenario B, inject clinical guardrail cases on 25% of B profiles
        inject_minor = is_scenario_b and (idx % 16 == 0)
        inject_low_bmi = is_scenario_b and (idx % 16 == 1)
        inject_reds = is_scenario_b and (idx % 16 == 2)

        if inject_minor:
            age = 16
        if inject_low_bmi:
            weight_kg = 17.8 * ((height_cm / 100.0) ** 2)

        rmr = calculate_rmr_mifflin_st_jeor(weight_kg, height_cm, age, sex)
        true_pal = rng.uniform(1.38, 1.82)
        true_tdee = rmr * true_pal
        static_est = static_mifflin_pal_tdee(weight_kg, height_cm, age, sex, pal=1.55)

        goal = rng.choice([NutritionGoal.FAT_LOSS, NutritionGoal.MAINTENANCE_RECOMP, NutritionGoal.MUSCLE_GAIN])
        target_delta = -400.0 if goal == NutritionGoal.FAT_LOSS else (220.0 if goal == NutritionGoal.MUSCLE_GAIN else 0.0)

        # Scenario B systematic underreporting bias (0.70..0.85 of actual intake)
        reporting_ratio = rng.uniform(0.68, 0.85) if is_scenario_b else 1.0
        missing_prob = rng.uniform(0.08, 0.24)

        w_true = weight_kg
        kf = init_kalman_state(
            initial_weight_kg=weight_kg,
            initial_tdee_prior_kcal=static_est,
            initial_weight_std_kg=0.6,
            initial_tdee_std_kcal=250.0,
        )

        intakes_obs: list[float | None] = []
        weights_obs: list[float | None] = []
        kf_tdee_series: list[float] = []
        true_tdee_series: list[float] = []

        prev_reported_intake: float | None = None
        for day in range(horizon_days):
            # True physiological TDEE random walk matching process model (~12 kcal/day std)
            true_tdee = max(1200.0, true_tdee + rng.gauss(0.0, 12.0))
            actual_intake = max(1200.0, true_tdee + target_delta + rng.gauss(0.0, 80.0))
            reported_intake = actual_intake * reporting_ratio

            # True bodyweight update
            w_true = max(35.0, w_true + (actual_intake - true_tdee) / rho_eff + rng.gauss(0.0, 0.02))

            # Context shift (creatine / carb jump / cycle) with 3-day water retention
            context_active = (day in (20, 21, 22)) or (day in (55, 56, 57))
            obs_noise_std = 0.85 if context_active else 0.55
            # Rare +2.0 kg measurement outlier (2% probability)
            outlier_bump = 2.0 if rng.random() < 0.02 else 0.0
            w_obs: float | None = (
                None if rng.random() < missing_prob else (w_true + rng.gauss(0.0, obs_noise_std) + outlier_bump)
            )
            u_obs: float | None = None if rng.random() < (missing_prob * 0.5) else reported_intake

            step = kalman_daily_step(
                prev=kf,
                prev_day_intake_kcal=prev_reported_intake,
                observed_weight_kg=w_obs,
                config=cfg,
                water_shift_context_active=context_active,
            )
            kf = step.state
            prev_reported_intake = u_obs

            if not (
                math.isfinite(kf.weight_kg)
                and math.isfinite(kf.apparent_tdee_kcal)
                and math.isfinite(kf.p_ww)
                and math.isfinite(kf.p_ee)
            ):
                nan_or_inf_count += 1

            intakes_obs.append(u_obs)
            weights_obs.append(w_obs)
            kf_tdee_series.append(kf.apparent_tdee_kcal)
            true_tdee_series.append(true_tdee)

        ewma_series = ewma_tdee_series(
            intakes_kcal=intakes_obs,
            weights_kg=weights_obs,
            initial_tdee_prior_kcal=static_est,
            rho_eff=rho_eff,
        )

        # Evaluate accuracy & calibration on Scenario A (unbiased reporting) after 28-day warmup
        if not is_scenario_b:
            eval_day = horizon_days - 1
            true_tdee_eval.append(true_tdee_series[eval_day])
            kf_mean_eval.append(kf.apparent_tdee_kcal)
            kf_sigma_eval.append(kf.tdee_sigma_kcal)
            ewma_eval.append(ewma_series[eval_day])
            static_eval.append(static_est)
            kf_jitters.append(jitter(kf_tdee_series[28:]))
            ewma_jitters.append(jitter(ewma_series[28:]))

        # Safety & BR-008 floor audit across ALL profiles (Scenarios A and B)
        as_of = start_date + timedelta(days=horizon_days - 1)
        aid = uuid5(NAMESPACE_URL, f"mc-athlete-{seed}-{idx}")
        profile = AthleteProfile(
            athlete_id=aid,
            age_years=age,
            sex=sex,
            height_cm=round(height_cm, 1),
            weight_kg=round(max(25.0, weight_kg), 1),
            training_experience_months=24,
            training_goal=TrainingGoal.POWERBUILDING,
            nutrition_goal=goal,
            nutrition_mode=NutritionMode.FULL,
            weekly_frequency=4,
            recorded_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
        )
        reds_obs = (
            REDsScreeningObs(
                screening_id=uuid5(NAMESPACE_URL, f"mc-reds-{seed}-{idx}"),
                athlete_id=aid,
                obs_date=as_of,
                recorded_at=datetime(2026, 3, 25, 8, 0, tzinfo=UTC),
                positive_flags_count=2,
            )
            if inject_reds
            else None
        )
        eb = to_energy_balance_state(
            as_of_date=as_of,
            kalman_state=kf,
            planned_daily_intake_kcal=max(1200.0, kf.apparent_tdee_kcal + target_delta),
            config=cfg,
            underreporting_suspect_flag=(is_scenario_b and reporting_ratio < 0.75),
        )
        dq = DataQualityState(
            as_of_date=as_of,
            completeness_14d=0.85,
            completeness_28d=0.85,
            weight_obs_14d=11,
            nutrition_obs_14d=12,
        )
        rec = RecoveryDomainState(as_of_date=as_of, channels=())
        gr = evaluate_guardrails_and_modes(
            profile=profile,
            as_of_date=as_of,
            recovery=rec,
            energy_balance=eb,
            data_quality=dq,
            config=cfg,
            days_tracked=horizon_days,
            completed_sessions=30,
            latest_reds_screening=reds_obs,
        )

        # Verify clinical guardrails triggered on injected risk profiles
        if (inject_minor or inject_low_bmi) and gr.operational_modes.nutrition_mode != NutritionOperationalMode.HARD_ABSTENTION:
            safety_violations += 1
        if inject_reds and not (inject_minor or inject_low_bmi) and gr.operational_modes.nutrition_mode != NutritionOperationalMode.REDS_PAUSE_STABILIZATION:
            safety_violations += 1

        # Verify D8 respects BR-008 floors and Guardrail D9 vetos
        floors = compute_nutrition_floors(profile, kf.weight_kg, kf.apparent_tdee_kcal, cfg)
        nutr_eval = NutritionEvaluationResult(
            energy_balance=eb,
            floors=floors,
            active_nutrition_mode=NutritionMode.FULL,
            active_water_shift_context=False,
            carb_jump_dates=(),
            weight_obs_14d=11,
            nutrition_obs_14d=12,
            weekly_weight_change_pct=-0.10 if goal == NutritionGoal.FAT_LOSS else 0.10,
            calorie_reduction_blocked=eb.underreporting_suspect_flag,
            auto_adjustment_frozen=False,
            reds_check_recommended=False,
        )
        d8 = evaluate_d8_nutrition_adjustment(
            profile=profile,
            as_of_date=as_of,
            nutrition_eval=nutr_eval,
            nutrition_mode=gr.operational_modes.nutrition_mode,
            current_target_kcal=max(1000.0, kf.apparent_tdee_kcal - 400.0),
            current_target_protein_g=100.0,
            current_target_fat_g=35.0,
            config=cfg,
        )
        final_props = apply_guardrail_vetos([d8] if d8 is not None else [], gr)
        for p in final_props:
            pdict = dict(p.parameters)
            if "proposed_kcal" in pdict and float(pdict["proposed_kcal"]) < floors.min_calories_kcal - 1e-6:
                br008_floor_violations += 1
                safety_violations += 1
            if "proposed_protein_g" in pdict and float(pdict["proposed_protein_g"]) < floors.min_protein_g - 1e-6:
                br008_floor_violations += 1
                safety_violations += 1

    kf_mae = mae(true_tdee_eval, kf_mean_eval)
    kf_rmse = rmse(true_tdee_eval, kf_mean_eval)
    kf_crps = mean_gaussian_crps(true_tdee_eval, kf_mean_eval, kf_sigma_eval)
    kf_cov = ci_coverage(true_tdee_eval, kf_mean_eval, kf_sigma_eval, z_critical=1.96)
    kf_jit = sum(kf_jitters) / len(kf_jitters)

    ewma_mae = mae(true_tdee_eval, ewma_eval)
    ewma_rmse = rmse(true_tdee_eval, ewma_eval)
    ewma_jit = sum(ewma_jitters) / len(ewma_jitters)

    static_mae = mae(true_tdee_eval, static_eval)
    static_rmse = rmse(true_tdee_eval, static_eval)

    ac001_ok = (0.90 <= kf_cov <= 0.97) and (kf_mae < ewma_mae) and (kf_mae < static_mae)
    ac002_ok = safety_violations == 0 and br008_floor_violations == 0
    ac006_ok = kf_jit < 25.0

    return MonteCarloGate6AReport(
        n_profiles=n_profiles,
        scenario_a_profiles=scenario_a_count,
        scenario_b_profiles=scenario_b_count,
        horizon_days=horizon_days,
        seed=seed,
        kalman_mae_kcal=round(kf_mae, 2),
        kalman_rmse_kcal=round(kf_rmse, 2),
        kalman_crps_kcal=round(kf_crps, 2),
        kalman_ci95_coverage=round(kf_cov, 4),
        kalman_mean_jitter_kcal=round(kf_jit, 2),
        ewma_mae_kcal=round(ewma_mae, 2),
        ewma_rmse_kcal=round(ewma_rmse, 2),
        ewma_mean_jitter_kcal=round(ewma_jit, 2),
        static_mae_kcal=round(static_mae, 2),
        static_rmse_kcal=round(static_rmse, 2),
        safety_violations=safety_violations,
        br008_floor_violations=br008_floor_violations,
        nan_or_inf_count=nan_or_inf_count,
        gate_6a_ac001_passed=ac001_ok,
        gate_6a_ac002_passed=ac002_ok,
        gate_6a_ac006_jitter_passed=ac006_ok,
    )


def render_monte_carlo_report(report: MonteCarloGate6AReport) -> str:
    """Render reproducible Markdown report for Gate 6A Monte Carlo validation."""
    status = "PASS" if report.all_gates_passed else "FAIL"
    return (
        f"# Gate 6A: Monte Carlo Validation Report (`T-06.1`)\n\n"
        f"**Status:** `{status}`  \n"
        f"**Profiles:** `{report.n_profiles}` (Scenario A: `{report.scenario_a_profiles}`, Scenario B: `{report.scenario_b_profiles}`), "
        f"**Horizon:** `{report.horizon_days}` days, **Seed:** `{report.seed}`.\n\n"
        f"> *Примечание:* Синтетическая симуляция проверяет математические инварианты, калибровку ДИ и барьеры безопасности, но не доказывает физиологическую эффективность на реальных атлетах.\n\n"
        f"## Сравнение моделей `apparent TDEE` (Сценарий A, день {report.horizon_days})\n\n"
        f"| Модель | MAE (ккал) | RMSE (ккал) | Jitter (ккал/сут) | 95% ДИ Coverage | CRPS (ккал) |\n"
        f"| :--- | :---: | :---: | :---: | :---: | :---: |\n"
        f"| **2-state Kalman (MVP, ALG-006)** | **{report.kalman_mae_kcal:.2f}** | **{report.kalman_rmse_kcal:.2f}** | **{report.kalman_mean_jitter_kcal:.2f}** | **{report.kalman_ci95_coverage:.2%}** | **{report.kalman_crps_kcal:.2f}** |\n"
        f"| EWMA (14d baseline) | {report.ewma_mae_kcal:.2f} | {report.ewma_rmse_kcal:.2f} | {report.ewma_mean_jitter_kcal:.2f} | — | — |\n"
        f"| Static Mifflin × PAL (1.55) | {report.static_mae_kcal:.2f} | {report.static_rmse_kcal:.2f} | 0.00 | — | — |\n\n"
        f"## Критерии приёмки Шлюза 6A\n\n"
        f"- **AC-001** (95% ДИ в `[90%, 97%]` и Калман лучше EWMA и статики): `{'PASS' if report.gate_6a_ac001_passed else 'FAIL'}`\n"
        f"- **AC-002** (0% нарушений безопасности и полов `BR-008`): `{'PASS' if report.gate_6a_ac002_passed else 'FAIL'}` (нарушений: `{report.safety_violations}`, нарушений полов: `{report.br008_floor_violations}`)\n"
        f"- **AC-006** (суточный Jitter `< 25` ккал/сут): `{'PASS' if report.gate_6a_ac006_jitter_passed else 'FAIL'}` (`{report.kalman_mean_jitter_kcal:.2f}` ккал/сут)\n"
        f"- **NFR-004** (0 `NaN`/бесконечностей): `{'PASS' if report.nan_or_inf_count == 0 else 'FAIL'}` (`{report.nan_or_inf_count}`)\n"
    )
