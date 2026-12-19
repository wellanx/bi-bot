"""ALG-006: Robust 2-state Kalman Filter in Joseph form for apparent TDEE (T-03.5).

Covers FR-014, ALG-006, NFR-004, TR-01, SC-06, SC-12, SC-13.
State vector: x_t = [W_t (kg), E_t (apparent TDEE kcal/day)]^T.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.state import EnergyBalanceState


@dataclass(frozen=True, slots=True)
class KalmanFilterState:
    """Internal 2-state Kalman filter belief (mean + full 2x2 symmetric P_t)."""

    weight_kg: float
    apparent_tdee_kcal: float
    p_ww: float
    p_we: float
    p_ee: float

    @property
    def tdee_sigma_kcal(self) -> float:
        return math.sqrt(self.p_ee)

    @property
    def tdee_ci95_half_width_kcal(self) -> float:
        return 1.96 * self.tdee_sigma_kcal


@dataclass(frozen=True, slots=True)
class KalmanStepOutput:
    """Result of one daily Kalman predict + optional robust Huber measurement update."""

    state: KalmanFilterState
    innovation_kg: float | None
    huber_weight: float | None
    effective_r_var: float | None
    updated_with_weight: bool


def init_kalman_state(
    initial_weight_kg: float,
    initial_tdee_prior_kcal: float,
    initial_weight_std_kg: float = 0.6,
    initial_tdee_std_kcal: float = 250.0,
) -> KalmanFilterState:
    """Initialize 2-state Kalman belief from baseline weight and RMR*PAL prior."""
    if initial_weight_kg <= 0.0 or initial_tdee_prior_kcal <= 0.0:
        raise ValueError("Initial weight and TDEE prior must be positive")
    return KalmanFilterState(
        weight_kg=initial_weight_kg,
        apparent_tdee_kcal=initial_tdee_prior_kcal,
        p_ww=initial_weight_std_kg * initial_weight_std_kg,
        p_we=0.0,
        p_ee=initial_tdee_std_kcal * initial_tdee_std_kcal,
    )


def _clamp_covariance(
    p_ww: float,
    p_we: float,
    p_ee: float,
    config: AlgorithmVersionSet,
) -> tuple[float, float, float]:
    """Enforce strict positive-definiteness and upper variance caps (TR-01)."""
    max_p_ww = config.val("alg006.max_p_ww_variance")
    max_p_ee = config.val("alg006.max_p_ee_variance")

    p_ww_c = min(max(p_ww, 1e-9), max_p_ww)
    p_ee_c = min(max(p_ee, 1e-6), max_p_ee)

    max_abs_cov = 0.9999 * math.sqrt(p_ww_c * p_ee_c)
    p_we_c = max(-max_abs_cov, min(max_abs_cov, p_we))
    return p_ww_c, p_we_c, p_ee_c


def kalman_daily_step(
    prev: KalmanFilterState,
    prev_day_intake_kcal: float | None,
    observed_weight_kg: float | None,
    config: AlgorithmVersionSet,
    water_shift_context_active: bool = False,
) -> KalmanStepOutput:
    """Execute one daily step of the robust 2-state Kalman filter (ALG-006, TR-01).

    - Missing weight: predict only (no hidden interpolation; covariance widens honestly).
    - Missing intake: zero expected drift with inflated weight process noise.
    - Observed weight: Huber-weighted measurement update in Joseph covariance form.
    """
    rho_eff = config.val("alg006.rho_eff_mvp_kcal_per_kg")
    q_w_std = config.val("alg006.q_weight_std_kg")
    q_e_std = config.val("alg006.q_tdee_std_kcal")

    a = -1.0 / rho_eff
    q_ww = q_w_std * q_w_std
    q_ee = q_e_std * q_e_std

    if prev_day_intake_kcal is None:
        w_pred = prev.weight_kg
        e_pred = prev.apparent_tdee_kcal
        # Unobserved intake adds daily energy balance uncertainty (~300 kcal/day)
        q_ww += (300.0 / rho_eff) ** 2
    else:
        w_pred = prev.weight_kg + (prev_day_intake_kcal - prev.apparent_tdee_kcal) / rho_eff
        e_pred = prev.apparent_tdee_kcal

    # Predict covariance: P^- = F P F^T + Q
    p_ww_pred = prev.p_ww + 2.0 * a * prev.p_we + (a * a) * prev.p_ee + q_ww
    p_we_pred = prev.p_we + a * prev.p_ee
    p_ee_pred = prev.p_ee + q_ee
    p_ww_pred, p_we_pred, p_ee_pred = _clamp_covariance(p_ww_pred, p_we_pred, p_ee_pred, config)

    if observed_weight_kg is None or not math.isfinite(observed_weight_kg):
        return KalmanStepOutput(
            state=KalmanFilterState(
                weight_kg=w_pred,
                apparent_tdee_kcal=e_pred,
                p_ww=p_ww_pred,
                p_we=p_we_pred,
                p_ee=p_ee_pred,
            ),
            innovation_kg=None,
            huber_weight=None,
            effective_r_var=None,
            updated_with_weight=False,
        )

    r0_std = (
        config.val("alg006.r0_context_std_kg")
        if water_shift_context_active
        else config.val("alg006.r0_base_std_kg")
    )
    r0_var = r0_std * r0_std
    huber_k = config.val("alg006.huber_k")

    innovation = observed_weight_kg - w_pred
    s0 = p_ww_pred + r0_var
    std_resid = abs(innovation) / math.sqrt(s0)

    if std_resid > huber_k:
        huber_w = huber_k / std_resid
        r_eff = r0_var / huber_w
    else:
        huber_w = 1.0
        r_eff = r0_var

    s_eff = p_ww_pred + r_eff
    k_w = p_ww_pred / s_eff
    k_e = p_we_pred / s_eff

    w_post = max(25.0, w_pred + k_w * innovation)
    e_post = max(500.0, e_pred + k_e * innovation)

    # Joseph stabilized covariance update: P+ = (I - K H) P^- (I - K H)^T + K R_eff K^T
    one_minus_kw = 1.0 - k_w
    p_ww_post = (one_minus_kw * one_minus_kw) * p_ww_pred + (k_w * k_w) * r_eff
    p_we_post = one_minus_kw * (-k_e * p_ww_pred + p_we_pred) + (k_w * k_e) * r_eff
    p_ee_post = (
        (k_e * k_e) * p_ww_pred
        - 2.0 * k_e * p_we_pred
        + p_ee_pred
        + (k_e * k_e) * r_eff
    )
    p_ww_post, p_we_post, p_ee_post = _clamp_covariance(p_ww_post, p_we_post, p_ee_post, config)

    return KalmanStepOutput(
        state=KalmanFilterState(
            weight_kg=w_post,
            apparent_tdee_kcal=e_post,
            p_ww=p_ww_post,
            p_we=p_we_post,
            p_ee=p_ee_post,
        ),
        innovation_kg=innovation,
        huber_weight=huber_w,
        effective_r_var=r_eff,
        updated_with_weight=True,
    )


def forecast_weight_kg(
    state: KalmanFilterState,
    planned_daily_intake_kcal: float,
    horizon_days: int,
    config: AlgorithmVersionSet,
) -> float:
    """Project weight over horizon_days given planned daily intake (ALG-006)."""
    if horizon_days < 0:
        raise ValueError("horizon_days must be >= 0")
    rho_eff = config.val("alg006.rho_eff_mvp_kcal_per_kg")
    return state.weight_kg + horizon_days * (
        planned_daily_intake_kcal - state.apparent_tdee_kcal
    ) / rho_eff


def to_energy_balance_state(
    as_of_date: date,
    kalman_state: KalmanFilterState,
    planned_daily_intake_kcal: float,
    config: AlgorithmVersionSet,
    scale_contradiction_flag: bool = False,
    underreporting_suspect_flag: bool = False,
    nutrition_epoch_id: UUID | None = None,
) -> EnergyBalanceState:
    """Convert KalmanFilterState into immutable EnergyBalanceState DTO with 14/28d forecasts."""
    return EnergyBalanceState(
        as_of_date=as_of_date,
        weight_kg_mean=kalman_state.weight_kg,
        apparent_tdee_kcal=kalman_state.apparent_tdee_kcal,
        p_ww=kalman_state.p_ww,
        p_we=kalman_state.p_we,
        p_ee=kalman_state.p_ee,
        forecast_w_14d_kg=forecast_weight_kg(
            kalman_state, planned_daily_intake_kcal, 14, config
        ),
        forecast_w_28d_kg=forecast_weight_kg(
            kalman_state, planned_daily_intake_kcal, 28, config
        ),
        scale_contradiction_flag=scale_contradiction_flag,
        underreporting_suspect_flag=underreporting_suspect_flag,
        nutrition_epoch_id=nutrition_epoch_id,
    )
