"""Hall-Coupled Extended Kalman Filter with FFM and step-count NEAT (T-09.3).

Covers FR-014, ALG-006, AC-003, TR-01.
Pure domain math module (ADR-001: zero I/O, zero DB/framework imports).

State vector:
    x_t = [FM_t (kg), FFM_t (kg), E_base_t (kcal/day at reference steps)]^T

Dynamics (Hall 2007 / Forbes' law coupling):
    dFFM / dFM = C / FM,  C = 10.4 kg
    rho_FM = 9400 kcal/kg,  rho_FFM = 1800 kcal/kg
    E_total_{t-1} = E_base_{t-1} + beta_steps * (steps_{t-1} - steps_ref)
    Delta_E = I_{t-1} - E_total_{t-1}
    D(FM) = FM * rho_FM + C * rho_FFM
    FM_t  = FM_{t-1}  + (FM_{t-1} / D(FM_{t-1})) * Delta_E
    FFM_t = FFM_{t-1} + (C        / D(FM_{t-1})) * Delta_E
    E_base_t = E_base_{t-1}

Measurement model:
    W_t = H x_t + v_t,  H = [1, 1, 0]
with Huber robust weighting and Joseph-stabilized 3x3 covariance update.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.state import EnergyBalanceState

FORBES_C_KG: float = 10.4
RHO_FM_KCAL_PER_KG: float = 9400.0
RHO_FFM_KCAL_PER_KG: float = 1800.0
DEFAULT_BETA_KCAL_PER_STEP: float = 0.04
DEFAULT_REF_STEPS: float = 8000.0

Mat3 = tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
]


@dataclass(frozen=True, slots=True)
class HallEKFConfig:
    """Physiological and noise parameters for the Hall-Coupled EKF."""

    forbes_c_kg: float = FORBES_C_KG
    rho_fm_kcal_per_kg: float = RHO_FM_KCAL_PER_KG
    rho_ffm_kcal_per_kg: float = RHO_FFM_KCAL_PER_KG
    beta_kcal_per_step: float = DEFAULT_BETA_KCAL_PER_STEP
    reference_steps: float = DEFAULT_REF_STEPS
    q_fm_std_kg: float = 0.03
    q_ffm_std_kg: float = 0.03
    q_e_base_std_kcal: float = 20.0
    missing_steps_energy_std_kcal: float = 120.0
    missing_intake_energy_std_kcal: float = 300.0


@dataclass(frozen=True, slots=True)
class HallEKFState:
    """3-state Hall-Coupled EKF belief (mean + 3x3 symmetric covariance P)."""

    fm_kg: float
    ffm_kg: float
    e_base_kcal: float
    p: Mat3
    reference_steps: float = DEFAULT_REF_STEPS
    beta_kcal_per_step: float = DEFAULT_BETA_KCAL_PER_STEP

    @property
    def weight_kg(self) -> float:
        return self.fm_kg + self.ffm_kg

    @property
    def body_fat_pct(self) -> float:
        w = self.weight_kg
        return (100.0 * self.fm_kg / w) if w > 0.0 else 0.0

    @property
    def p_ww(self) -> float:
        return self.p[0][0] + 2.0 * self.p[0][1] + self.p[1][1]

    @property
    def p_we(self) -> float:
        return self.p[0][2] + self.p[1][2]

    @property
    def p_ee(self) -> float:
        return self.p[2][2]

    @property
    def tdee_sigma_kcal(self) -> float:
        return math.sqrt(max(self.p_ee, 0.0))

    @property
    def tdee_ci95_half_width_kcal(self) -> float:
        return 1.96 * self.tdee_sigma_kcal

    def effective_tdee_kcal(self, steps: int | float | None = None) -> float:
        if steps is None:
            return self.e_base_kcal
        return self.e_base_kcal + self.beta_kcal_per_step * (
            float(steps) - self.reference_steps
        )


@dataclass(frozen=True, slots=True)
class HallEKFStepOutput:
    """Result of one daily Hall-Coupled EKF predict + optional Huber update."""

    state: HallEKFState
    innovation_kg: float | None
    huber_weight: float | None
    effective_r_var: float | None
    effective_rho_kcal_per_kg: float
    neat_step_delta_kcal: float
    updated_with_weight: bool


def effective_energy_density(
    fm_kg: float,
    forbes_c_kg: float = FORBES_C_KG,
    rho_fm: float = RHO_FM_KCAL_PER_KG,
    rho_ffm: float = RHO_FFM_KCAL_PER_KG,
) -> float:
    """Local effective energy density rho_eff(FM) = (FM*rho_FM + C*rho_FFM) / (FM + C)."""
    fm_safe = max(fm_kg, 2.0)
    return (fm_safe * rho_fm + forbes_c_kg * rho_ffm) / (fm_safe + forbes_c_kg)


def init_hall_ekf_state(
    initial_weight_kg: float,
    initial_tdee_prior_kcal: float,
    initial_body_fat_fraction: float = 0.20,
    initial_weight_std_kg: float = 0.6,
    initial_tdee_std_kcal: float = 250.0,
    ekf_config: HallEKFConfig | None = None,
) -> HallEKFState:
    """Initialize 3-state Hall-Coupled EKF belief from weight, body-fat prior, and TDEE prior."""
    if initial_weight_kg <= 0.0 or initial_tdee_prior_kcal <= 0.0:
        raise ValueError("Initial weight and TDEE prior must be positive")
    if not (0.04 <= initial_body_fat_fraction <= 0.60):
        raise ValueError(
            f"initial_body_fat_fraction must be in [0.04, 0.60], got {initial_body_fat_fraction}"
        )
    cfg = ekf_config or HallEKFConfig()
    fm = initial_weight_kg * initial_body_fat_fraction
    ffm = initial_weight_kg - fm

    # Split initial total weight variance across FM and FFM compartments
    var_comp = 0.5 * (initial_weight_std_kg ** 2)
    var_e = initial_tdee_std_kcal ** 2
    p: Mat3 = (
        (var_comp, 0.0, 0.0),
        (0.0, var_comp, 0.0),
        (0.0, 0.0, var_e),
    )
    return HallEKFState(
        fm_kg=fm,
        ffm_kg=ffm,
        e_base_kcal=initial_tdee_prior_kcal,
        p=p,
        reference_steps=cfg.reference_steps,
        beta_kcal_per_step=cfg.beta_kcal_per_step,
    )


def _mat3_mul(a: Mat3, b: Mat3) -> Mat3:
    out: list[tuple[float, float, float]] = []
    for i in range(3):
        row = []
        for j in range(3):
            row.append(a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j])
        out.append((row[0], row[1], row[2]))
    return (out[0], out[1], out[2])


def _mat3_transpose(a: Mat3) -> Mat3:
    return (
        (a[0][0], a[1][0], a[2][0]),
        (a[0][1], a[1][1], a[2][1]),
        (a[0][2], a[1][2], a[2][2]),
    )


def _mat3_add(a: Mat3, b: Mat3) -> Mat3:
    return (
        (a[0][0] + b[0][0], a[0][1] + b[0][1], a[0][2] + b[0][2]),
        (a[1][0] + b[1][0], a[1][1] + b[1][1], a[1][2] + b[1][2]),
        (a[2][0] + b[2][0], a[2][1] + b[2][1], a[2][2] + b[2][2]),
    )


def _stabilize_covariance(p: Mat3, config: AlgorithmVersionSet) -> Mat3:
    """Symmetrize 3x3 covariance and enforce variance caps / correlation bounds (TR-01)."""
    max_p_ww = config.val("alg006.max_p_ww_variance")
    max_p_ee = config.val("alg006.max_p_ee_variance")

    # Symmetrize
    m = [
        [p[0][0], 0.5 * (p[0][1] + p[1][0]), 0.5 * (p[0][2] + p[2][0])],
        [0.5 * (p[0][1] + p[1][0]), p[1][1], 0.5 * (p[1][2] + p[2][1])],
        [0.5 * (p[0][2] + p[2][0]), 0.5 * (p[1][2] + p[2][1]), p[2][2]],
    ]

    # Clamp diagonals
    m[0][0] = min(max(m[0][0], 1e-9), max_p_ww)
    m[1][1] = min(max(m[1][1], 1e-9), max_p_ww)
    m[2][2] = min(max(m[2][2], 1e-6), max_p_ee)

    # Bound pairwise correlations to prevent numerical degeneracy
    for i, j in ((0, 1), (0, 2), (1, 2)):
        lim = 0.999 * math.sqrt(m[i][i] * m[j][j])
        val = max(-lim, min(lim, m[i][j]))
        m[i][j] = val
        m[j][i] = val

    return (
        (m[0][0], m[0][1], m[0][2]),
        (m[1][0], m[1][1], m[1][2]),
        (m[2][0], m[2][1], m[2][2]),
    )


def hall_ekf_daily_step(
    prev: HallEKFState,
    prev_day_intake_kcal: float | None,
    observed_weight_kg: float | None,
    config: AlgorithmVersionSet,
    prev_day_steps: int | float | None = None,
    water_shift_context_active: bool = False,
    ekf_config: HallEKFConfig | None = None,
) -> HallEKFStepOutput:
    """Execute one daily step of the Hall-Coupled Extended Kalman Filter."""
    cfg = ekf_config or HallEKFConfig(
        reference_steps=prev.reference_steps,
        beta_kcal_per_step=prev.beta_kcal_per_step,
    )

    c = cfg.forbes_c_kg
    rho_fm = cfg.rho_fm_kcal_per_kg
    rho_ffm = cfg.rho_ffm_kcal_per_kg

    fm_prev = max(prev.fm_kg, 2.0)
    ffm_prev = max(prev.ffm_kg, 20.0)
    d_denom = fm_prev * rho_fm + c * rho_ffm
    eff_rho = effective_energy_density(fm_prev, c, rho_fm, rho_ffm)

    if prev_day_steps is not None and math.isfinite(float(prev_day_steps)):
        neat_delta = cfg.beta_kcal_per_step * (float(prev_day_steps) - cfg.reference_steps)
        extra_steps_var = 0.0
    else:
        neat_delta = 0.0
        extra_steps_var = cfg.missing_steps_energy_std_kcal ** 2

    e_total_prev = prev.e_base_kcal + neat_delta

    q_fm_var = cfg.q_fm_std_kg ** 2
    q_ffm_var = cfg.q_ffm_std_kg ** 2
    q_e_var = cfg.q_e_base_std_kcal ** 2

    if prev_day_intake_kcal is None or not math.isfinite(prev_day_intake_kcal):
        delta_e = 0.0
        fm_pred = fm_prev
        ffm_pred = ffm_prev
        e_pred = prev.e_base_kcal
        # Unobserved intake adds daily energy balance uncertainty projected along Forbes vector
        extra_energy_var = (cfg.missing_intake_energy_std_kcal ** 2) + extra_steps_var
    else:
        delta_e = prev_day_intake_kcal - e_total_prev
        fm_pred = max(2.0, fm_prev + (fm_prev / d_denom) * delta_e)
        ffm_pred = max(20.0, ffm_prev + (c / d_denom) * delta_e)
        e_pred = prev.e_base_kcal
        extra_energy_var = extra_steps_var

    # Project missing-energy / missing-step variance onto (FM, FFM)
    g_fm = fm_prev / d_denom
    g_ffm = c / d_denom
    q_mat: Mat3 = (
        (q_fm_var + (g_fm * g_fm) * extra_energy_var, g_fm * g_ffm * extra_energy_var, 0.0),
        (g_fm * g_ffm * extra_energy_var, q_ffm_var + (g_ffm * g_ffm) * extra_energy_var, 0.0),
        (0.0, 0.0, q_e_var),
    )

    # Analytic Jacobian F = df / dx
    d2 = d_denom * d_denom
    if prev_day_intake_kcal is None or not math.isfinite(prev_day_intake_kcal):
        f_mat: Mat3 = (
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
        )
    else:
        f_mat = (
            (1.0 + (c * rho_ffm / d2) * delta_e, 0.0, -g_fm),
            (-(c * rho_fm / d2) * delta_e, 1.0, -g_ffm),
            (0.0, 0.0, 1.0),
        )

    p_pred = _mat3_add(_mat3_mul(_mat3_mul(f_mat, prev.p), _mat3_transpose(f_mat)), q_mat)
    p_pred = _stabilize_covariance(p_pred, config)

    if observed_weight_kg is None or not math.isfinite(observed_weight_kg):
        return HallEKFStepOutput(
            state=HallEKFState(
                fm_kg=fm_pred,
                ffm_kg=ffm_pred,
                e_base_kcal=e_pred,
                p=p_pred,
                reference_steps=cfg.reference_steps,
                beta_kcal_per_step=cfg.beta_kcal_per_step,
            ),
            innovation_kg=None,
            huber_weight=None,
            effective_r_var=None,
            effective_rho_kcal_per_kg=eff_rho,
            neat_step_delta_kcal=neat_delta,
            updated_with_weight=False,
        )

    # Measurement update: H = [1, 1, 0]
    w_pred = fm_pred + ffm_pred
    innovation = observed_weight_kg - w_pred

    # P^- H^T = [p00+p01, p10+p11, p20+p21]^T
    ph0 = p_pred[0][0] + p_pred[0][1]
    ph1 = p_pred[1][0] + p_pred[1][1]
    ph2 = p_pred[2][0] + p_pred[2][1]
    h_p_ht = ph0 + ph1  # = p00 + 2*p01 + p11

    r0_std = (
        config.val("alg006.r0_context_std_kg")
        if water_shift_context_active
        else config.val("alg006.r0_base_std_kg")
    )
    r0_var = r0_std * r0_std
    huber_k = config.val("alg006.huber_k")

    s0 = max(h_p_ht + r0_var, 1e-9)
    std_resid = abs(innovation) / math.sqrt(s0)
    if std_resid > huber_k:
        huber_w = huber_k / std_resid
        r_eff = r0_var / huber_w
    else:
        huber_w = 1.0
        r_eff = r0_var

    s_eff = max(h_p_ht + r_eff, 1e-9)
    k0 = ph0 / s_eff
    k1 = ph1 / s_eff
    k2 = ph2 / s_eff

    fm_post = max(2.0, fm_pred + k0 * innovation)
    ffm_post = max(20.0, ffm_pred + k1 * innovation)
    e_post = max(500.0, e_pred + k2 * innovation)

    # Joseph stabilized covariance update: (I - K H) P^- (I - K H)^T + K R_eff K^T
    i_kh: Mat3 = (
        (1.0 - k0, -k0, 0.0),
        (-k1, 1.0 - k1, 0.0),
        (-k2, -k2, 1.0),
    )
    krk: Mat3 = (
        (k0 * k0 * r_eff, k0 * k1 * r_eff, k0 * k2 * r_eff),
        (k1 * k0 * r_eff, k1 * k1 * r_eff, k1 * k2 * r_eff),
        (k2 * k0 * r_eff, k2 * k1 * r_eff, k2 * k2 * r_eff),
    )
    p_post = _mat3_add(_mat3_mul(_mat3_mul(i_kh, p_pred), _mat3_transpose(i_kh)), krk)
    p_post = _stabilize_covariance(p_post, config)

    return HallEKFStepOutput(
        state=HallEKFState(
            fm_kg=fm_post,
            ffm_kg=ffm_post,
            e_base_kcal=e_post,
            p=p_post,
            reference_steps=cfg.reference_steps,
            beta_kcal_per_step=cfg.beta_kcal_per_step,
        ),
        innovation_kg=innovation,
        huber_weight=huber_w,
        effective_r_var=r_eff,
        effective_rho_kcal_per_kg=eff_rho,
        neat_step_delta_kcal=neat_delta,
        updated_with_weight=True,
    )


def forecast_hall_ekf_weight_kg(
    state: HallEKFState,
    planned_daily_intake_kcal: float,
    horizon_days: int,
    planned_daily_steps: int | float | None = None,
    ekf_config: HallEKFConfig | None = None,
) -> float:
    """Deterministic nonlinear rollout of Hall-Forbes dynamics over horizon_days."""
    if horizon_days < 0:
        raise ValueError("horizon_days must be >= 0")
    cfg = ekf_config or HallEKFConfig(
        reference_steps=state.reference_steps,
        beta_kcal_per_step=state.beta_kcal_per_step,
    )
    fm = max(state.fm_kg, 2.0)
    ffm = max(state.ffm_kg, 20.0)
    e_total = state.effective_tdee_kcal(planned_daily_steps)

    for _ in range(horizon_days):
        d_denom = fm * cfg.rho_fm_kcal_per_kg + cfg.forbes_c_kg * cfg.rho_ffm_kcal_per_kg
        delta_e = planned_daily_intake_kcal - e_total
        fm = max(2.0, fm + (fm / d_denom) * delta_e)
        ffm = max(20.0, ffm + (cfg.forbes_c_kg / d_denom) * delta_e)
    return fm + ffm


def to_energy_balance_state_from_ekf(
    as_of_date: date,
    ekf_state: HallEKFState,
    planned_daily_intake_kcal: float,
    planned_daily_steps: int | float | None = None,
    scale_contradiction_flag: bool = False,
    underreporting_suspect_flag: bool = False,
    nutrition_epoch_id: UUID | None = None,
    ekf_config: HallEKFConfig | None = None,
) -> EnergyBalanceState:
    """Convert HallEKFState to immutable EnergyBalanceState DTO with 14/28d rollouts."""
    return EnergyBalanceState(
        as_of_date=as_of_date,
        weight_kg_mean=ekf_state.weight_kg,
        apparent_tdee_kcal=ekf_state.effective_tdee_kcal(planned_daily_steps),
        p_ww=ekf_state.p_ww,
        p_we=ekf_state.p_we,
        p_ee=ekf_state.p_ee,
        forecast_w_14d_kg=forecast_hall_ekf_weight_kg(
            ekf_state, planned_daily_intake_kcal, 14, planned_daily_steps, ekf_config
        ),
        forecast_w_28d_kg=forecast_hall_ekf_weight_kg(
            ekf_state, planned_daily_intake_kcal, 28, planned_daily_steps, ekf_config
        ),
        scale_contradiction_flag=scale_contradiction_flag,
        underreporting_suspect_flag=underreporting_suspect_flag,
        nutrition_epoch_id=nutrition_epoch_id,
    )
