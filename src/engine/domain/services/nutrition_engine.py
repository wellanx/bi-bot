"""M4 Nutrition Engine: macro modes, BR-008 floors, carb jumps, and contradictions (T-04.4).

Covers FR-003, FR-014, BR-003, BR-008, ALG-006, SC-12, SC-13, SC-14, SC-15, SC-16.
Pure domain service (ADR-001): deterministic, zero DB/IO/clock dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median
from uuid import UUID

from engine.domain.config import AlgorithmVersionSet
from engine.domain.math.kalman_energy import (
    KalmanFilterState,
    init_kalman_state,
    kalman_daily_step,
    to_energy_balance_state,
)
from engine.domain.math.robust_stats import theil_sen_slope_ci90
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    ContextEventObs,
    ContextEventType,
    DailyBodyweightObs,
    DailyNutritionObs,
    NutritionGoal,
    NutritionMode,
    QCStatus,
    build_daily_grid,
    derive_profile_metrics,
)
from engine.domain.models.state import EnergyBalanceState

_VALID_QC = frozenset({QCStatus.VALID, QCStatus.CONFIRMED_OUTLIER})
_WATER_SHIFT_EVENTS = frozenset(
    {
        ContextEventType.CREATINE_START,
        ContextEventType.MENSTRUATION_START,
        ContextEventType.FLIGHT_TRAVEL,
    }
)


@dataclass(frozen=True, slots=True)
class NutritionFloors:
    """Hard physiological nutrition floors enforced by BR-008 and FR-003."""

    min_calories_kcal: float
    min_protein_g: float
    min_fat_g: float | None
    fat_floor_check_enabled: bool
    carb_r0_adjustment_enabled: bool
    rmr_floor_kcal: float
    sex_absolute_floor_kcal: float
    tdee_deficit_floor_kcal: float


@dataclass(frozen=True, slots=True)
class ClampedNutritionTargets:
    """Result of applying BR-008 hard floors to proposed daily targets."""

    calories_kcal: float
    protein_g: float
    fat_g: float | None
    was_clamped: bool
    clamped_reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NutritionEvaluationResult:
    """Complete M4 nutrition & energy balance evaluation snapshot at as_of_date."""

    energy_balance: EnergyBalanceState
    floors: NutritionFloors
    active_nutrition_mode: NutritionMode
    active_water_shift_context: bool
    carb_jump_dates: tuple[date, ...]
    weight_obs_14d: int
    nutrition_obs_14d: int
    weekly_weight_change_pct: float | None
    calorie_reduction_blocked: bool
    auto_adjustment_frozen: bool
    reds_check_recommended: bool


def estimate_lbm_boer_kg(weight_kg: float, height_cm: float, sex: BiologicalSex) -> float:
    """Conservative anthropometric LBM estimate (Boer formula) without consumer BIA (BR-002)."""
    if sex == BiologicalSex.MALE:
        raw = 0.407 * weight_kg + 0.267 * height_cm - 19.2
    else:
        raw = 0.252 * weight_kg + 0.473 * height_cm - 48.3
    return max(0.55 * weight_kg, min(0.90 * weight_kg, raw))


def compute_nutrition_floors(
    profile: AthleteProfile,
    weight_kg: float,
    apparent_tdee_kcal: float,
    config: AlgorithmVersionSet,
    target_kcal_for_fat_floor: float | None = None,
    in_deficit: bool | None = None,
    lbm_kg: float | None = None,
) -> NutritionFloors:
    """Compute BR-008 calorie, protein, and (FULL-mode only) fat floors (FR-003, BR-008)."""
    metrics = derive_profile_metrics(profile)
    rmr_floor = config.val("br008.min_rmr_multiplier") * metrics.rmr_kcal
    sex_floor = (
        config.val("br008.min_kcal_male")
        if profile.sex == BiologicalSex.MALE
        else config.val("br008.min_kcal_female")
    )
    tdee_floor = (1.0 - config.val("br008.max_deficit_tdee_fraction")) * apparent_tdee_kcal
    min_calories = max(rmr_floor, sex_floor, tdee_floor)

    is_deficit = (
        in_deficit if in_deficit is not None else (profile.nutrition_goal == NutritionGoal.FAT_LOSS)
    )
    base_protein = config.val("br008.min_protein_g_per_kg") * weight_kg
    if is_deficit:
        eff_lbm = (
            lbm_kg
            if lbm_kg is not None and lbm_kg > 0.0
            else estimate_lbm_boer_kg(weight_kg, profile.height_cm, profile.sex)
        )
        deficit_protein = config.val("br008.min_protein_deficit_g_per_kg_lbm") * eff_lbm
        min_protein = max(base_protein, deficit_protein)
    else:
        min_protein = base_protein

    if profile.nutrition_mode == NutritionMode.FULL:
        kcal_ref = max(target_kcal_for_fat_floor or min_calories, min_calories)
        fat_by_bw = config.val("br008.min_fat_g_per_kg") * weight_kg
        fat_by_kcal = (config.val("br008.min_fat_kcal_fraction") * kcal_ref) / 9.0
        min_fat: float | None = round(max(fat_by_bw, fat_by_kcal), 1)
        fat_enabled = True
        carb_enabled = True
    else:
        # Explicitly disabled in BASIC mode (FR-003, DEC-05)
        min_fat = None
        fat_enabled = False
        carb_enabled = False

    return NutritionFloors(
        min_calories_kcal=round(min_calories, 1),
        min_protein_g=round(min_protein, 1),
        min_fat_g=min_fat,
        fat_floor_check_enabled=fat_enabled,
        carb_r0_adjustment_enabled=carb_enabled,
        rmr_floor_kcal=round(rmr_floor, 1),
        sex_absolute_floor_kcal=round(sex_floor, 1),
        tdee_deficit_floor_kcal=round(tdee_floor, 1),
    )


def enforce_nutrition_floors(
    proposed_calories_kcal: float,
    proposed_protein_g: float,
    proposed_fat_g: float | None,
    floors: NutritionFloors,
) -> ClampedNutritionTargets:
    """Clamp proposed daily targets against BR-008 floors with explicit audit reasons."""
    reasons: list[str] = []
    kcal = proposed_calories_kcal
    protein = proposed_protein_g
    fat = proposed_fat_g

    if kcal < floors.min_calories_kcal:
        kcal = floors.min_calories_kcal
        reasons.append("calories_clamped_to_br008_floor")

    if protein < floors.min_protein_g:
        protein = floors.min_protein_g
        reasons.append("protein_clamped_to_br008_floor")

    if floors.fat_floor_check_enabled and floors.min_fat_g is not None:
        if fat is None or fat < floors.min_fat_g:
            fat = floors.min_fat_g
            reasons.append("fat_clamped_to_br008_floor")

    return ClampedNutritionTargets(
        calories_kcal=round(kcal, 1),
        protein_g=round(protein, 1),
        fat_g=round(fat, 1) if fat is not None else None,
        was_clamped=bool(reasons),
        clamped_reasons=tuple(reasons),
    )


def detect_water_shift_dates(
    nutrition_obs: Sequence[DailyNutritionObs],
    context_events: Sequence[ContextEventObs],
    as_of_date: date,
    config: AlgorithmVersionSet,
) -> tuple[frozenset[date], tuple[date, ...]]:
    """Identify dates where R0 expands (0.55 -> 0.85) for 3 days due to context or carb jumps.

    Carb jump detection runs ONLY on NutritionMode.FULL records (FR-003, SC-12).
    """
    window_days = config.intval("alg006.r0_context_days")
    carb_jump_threshold = config.val("alg006.carb_jump_threshold_g")

    water_dates: set[date] = set()
    for ev in context_events:
        if ev.obs_date <= as_of_date and ev.event_type in _WATER_SHIFT_EVENTS:
            for offset in range(window_days):
                d = ev.obs_date + timedelta(days=offset)
                if d <= as_of_date:
                    water_dates.add(d)

    # Carb jumps (>100 g/day) in FULL mode only
    full_nutr = sorted(
        (
            n
            for n in nutrition_obs
            if n.obs_date <= as_of_date
            and n.qc_status in _VALID_QC
            and n.carb_r0_adjustment_enabled
            and n.carbs_g is not None
        ),
        key=lambda x: x.obs_date,
    )

    carb_jump_dates: list[date] = []
    for idx, obs in enumerate(full_nutr):
        prior_window = [
            prev.carbs_g
            for prev in full_nutr[:idx]
            if prev.carbs_g is not None and 1 <= (obs.obs_date - prev.obs_date).days <= 7
        ]
        if not prior_window:
            continue
        ref_carbs = float(median(prior_window))
        assert obs.carbs_g is not None
        if (obs.carbs_g - ref_carbs) > carb_jump_threshold:
            carb_jump_dates.append(obs.obs_date)
            for offset in range(window_days):
                d = obs.obs_date + timedelta(days=offset)
                if d <= as_of_date:
                    water_dates.add(d)

    return frozenset(water_dates), tuple(carb_jump_dates)


def _compute_weekly_weight_change_pct(
    bw_window: Sequence[DailyBodyweightObs],
) -> float | None:
    """Estimate weekly bodyweight rate of change (% BW/week) via Theil-Sen over >= 4 obs."""
    if len(bw_window) < 4:
        return None
    ordered = sorted(bw_window, key=lambda o: o.obs_date)
    start_d = ordered[0].obs_date
    xs = [float((o.obs_date - start_d).days) for o in ordered]
    ys = [o.weight_kg for o in ordered]
    if xs[-1] < 5.0:
        return None
    ts = theil_sen_slope_ci90(xs, ys)
    if ts is None:
        return None
    ref_weight = float(median(ys))
    if ref_weight <= 0.0:
        return None
    return (ts.slope * 7.0 / ref_weight) * 100.0


def evaluate_nutrition_domain_state(
    profile: AthleteProfile,
    as_of_date: date,
    bodyweight_obs: Sequence[DailyBodyweightObs],
    nutrition_obs: Sequence[DailyNutritionObs],
    context_events: Sequence[ContextEventObs],
    config: AlgorithmVersionSet,
    initial_tdee_prior_kcal: float | None = None,
    planned_daily_intake_kcal: float | None = None,
    lbm_kg: float | None = None,
) -> NutritionEvaluationResult:
    """Evaluate M4 energy balance, BR-008 floors, carb jumps, and scale/underreporting flags.

    Strict zero-lookahead: ignores any observation with obs_date > as_of_date.
    """
    valid_bw = sorted(
        (b for b in bodyweight_obs if b.obs_date <= as_of_date and b.qc_status in _VALID_QC),
        key=lambda x: x.obs_date,
    )
    valid_nutr = sorted(
        (n for n in nutrition_obs if n.obs_date <= as_of_date and n.qc_status in _VALID_QC),
        key=lambda x: x.obs_date,
    )

    metrics = derive_profile_metrics(profile)
    prior_tdee = (
        initial_tdee_prior_kcal
        if initial_tdee_prior_kcal is not None and initial_tdee_prior_kcal > 0.0
        else round(1.5 * metrics.rmr_kcal, 1)
    )
    init_weight = valid_bw[0].weight_kg if valid_bw else profile.weight_kg
    kf_state: KalmanFilterState = init_kalman_state(
        initial_weight_kg=init_weight,
        initial_tdee_prior_kcal=prior_tdee,
    )

    water_shift_dates, carb_jump_dates = detect_water_shift_dates(
        nutrition_obs=valid_nutr,
        context_events=context_events,
        as_of_date=as_of_date,
        config=config,
    )

    bw_by_date: dict[date, DailyBodyweightObs] = {b.obs_date: b for b in valid_bw}
    nutr_by_date: dict[date, DailyNutritionObs] = {n.obs_date: n for n in valid_nutr}

    all_dates = [b.obs_date for b in valid_bw] + [n.obs_date for n in valid_nutr]
    current_epoch_id: UUID | None = None
    active_mode = profile.nutrition_mode

    if all_dates:
        start_date = min(all_dates)
        bw_grid = build_daily_grid(start_date, as_of_date, bw_by_date)
        nutr_grid = build_daily_grid(start_date, as_of_date, nutr_by_date)
        prev_intake: float | None = None
        for (d, bw_item), (_, nutr_item) in zip(bw_grid, nutr_grid, strict=True):
            if nutr_item is not None:
                active_mode = nutr_item.mode
                if (
                    nutr_item.epoch_id is not None
                    and current_epoch_id is not None
                    and nutr_item.epoch_id != current_epoch_id
                ):
                    # New nutrition logging epoch -> widen TDEE covariance (FR-005, SC-14)
                    kf_state = KalmanFilterState(
                        weight_kg=kf_state.weight_kg,
                        apparent_tdee_kcal=kf_state.apparent_tdee_kcal,
                        p_ww=kf_state.p_ww,
                        p_we=0.0,
                        p_ee=max(kf_state.p_ee, 250.0 * 250.0),
                    )
                if nutr_item.epoch_id is not None:
                    current_epoch_id = nutr_item.epoch_id

            step_out = kalman_daily_step(
                prev=kf_state,
                prev_day_intake_kcal=prev_intake,
                observed_weight_kg=bw_item.weight_kg if bw_item is not None else None,
                config=config,
                water_shift_context_active=(d in water_shift_dates),
            )
            kf_state = step_out.state
            prev_intake = nutr_item.calories_kcal if nutr_item is not None else None

    # 14-day window metrics for contradiction checks (SC-15, SC-16)
    win14_start = as_of_date - timedelta(days=13)
    bw_14d = [b for b in valid_bw if b.obs_date >= win14_start]
    nutr_14d = [n for n in valid_nutr if n.obs_date >= win14_start]
    weekly_rate_pct = _compute_weekly_weight_change_pct(bw_14d)

    median_intake_14d = (
        float(median([n.calories_kcal for n in nutr_14d])) if nutr_14d else None
    )
    rmr_floor = config.val("br008.min_rmr_multiplier") * metrics.rmr_kcal

    # SC-15 (BR-008): Reported intake < 1.1*RMR while weight is stable or rising
    underreporting_suspect = False
    if (
        median_intake_14d is not None
        and len(nutr_14d) >= 5
        and weekly_rate_pct is not None
        and median_intake_14d < rmr_floor
        and weekly_rate_pct >= -0.15
    ):
        underreporting_suspect = True

    # SC-16: Involuntary weight loss (>0.5%/wk) while reporting surplus
    scale_contradiction = False
    reported_surplus = (
        median_intake_14d is not None
        and (
            median_intake_14d >= kf_state.apparent_tdee_kcal + 100.0
            or (
                profile.nutrition_goal == NutritionGoal.MUSCLE_GAIN
                and median_intake_14d >= min(kf_state.apparent_tdee_kcal, prior_tdee)
            )
        )
    )
    if (
        reported_surplus
        and len(nutr_14d) >= 5
        and weekly_rate_pct is not None
        and weekly_rate_pct < -0.5
    ):
        scale_contradiction = True

    planned_kcal = (
        planned_daily_intake_kcal
        if planned_daily_intake_kcal is not None
        else (median_intake_14d if median_intake_14d is not None else kf_state.apparent_tdee_kcal)
    )

    energy_balance = to_energy_balance_state(
        as_of_date=as_of_date,
        kalman_state=kf_state,
        planned_daily_intake_kcal=planned_kcal,
        config=config,
        scale_contradiction_flag=scale_contradiction,
        underreporting_suspect_flag=underreporting_suspect,
        nutrition_epoch_id=current_epoch_id,
    )

    # Effective profile mode reflects latest active nutrition mode
    effective_profile = (
        profile
        if active_mode == profile.nutrition_mode
        else AthleteProfile(
            athlete_id=profile.athlete_id,
            age_years=profile.age_years,
            sex=profile.sex,
            height_cm=profile.height_cm,
            weight_kg=profile.weight_kg,
            training_experience_months=profile.training_experience_months,
            training_goal=profile.training_goal,
            nutrition_goal=profile.nutrition_goal,
            nutrition_mode=active_mode,
            weekly_frequency=profile.weekly_frequency,
            recorded_at=profile.recorded_at,
            timezone=profile.timezone,
            equipment=profile.equipment,
            is_elite=profile.is_elite,
            competitive_profile=profile.competitive_profile,
            target_meet_date=profile.target_meet_date,
            is_pregnant=profile.is_pregnant,
            has_eating_disorder_history=profile.has_eating_disorder_history,
            medical_contraindications=profile.medical_contraindications,
        )
    )

    floors = compute_nutrition_floors(
        profile=effective_profile,
        weight_kg=kf_state.weight_kg,
        apparent_tdee_kcal=kf_state.apparent_tdee_kcal,
        config=config,
        target_kcal_for_fat_floor=planned_kcal,
        lbm_kg=lbm_kg,
    )

    return NutritionEvaluationResult(
        energy_balance=energy_balance,
        floors=floors,
        active_nutrition_mode=active_mode,
        active_water_shift_context=(as_of_date in water_shift_dates),
        carb_jump_dates=carb_jump_dates,
        weight_obs_14d=len(bw_14d),
        nutrition_obs_14d=len(nutr_14d),
        weekly_weight_change_pct=(
            round(weekly_rate_pct, 3) if weekly_rate_pct is not None else None
        ),
        calorie_reduction_blocked=(underreporting_suspect or scale_contradiction),
        auto_adjustment_frozen=scale_contradiction,
        reds_check_recommended=scale_contradiction,
    )
