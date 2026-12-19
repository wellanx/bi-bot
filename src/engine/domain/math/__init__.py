"""Pure mathematical core (EP-03 + EP-09: ALG-001 through ALG-006 & Hall EKF)."""

from engine.domain.math.changepoints import (
    CusumStepResult,
    PeltResult,
    cusum_step,
    detect_pelt_changepoints,
    run_lower_cusum,
)
from engine.domain.math.e1rm import (
    E1RMEstimate,
    estimate_set_e1rm,
    inverse_variance_smooth_e1rm,
)
from engine.domain.math.hall_ekf import (
    HallEKFConfig,
    HallEKFState,
    HallEKFStepOutput,
    effective_energy_density,
    forecast_hall_ekf_weight_kg,
    hall_ekf_daily_step,
    init_hall_ekf_state,
    to_energy_balance_state_from_ekf,
)
from engine.domain.math.kalman_energy import (
    KalmanFilterState,
    KalmanStepOutput,
    forecast_weight_kg,
    init_kalman_state,
    kalman_daily_step,
    to_energy_balance_state,
)
from engine.domain.math.robust_stats import (
    TheilSenResult,
    bayesian_shrinkage_weight,
    median_and_mad,
    modified_z_score,
    shrunk_estimate,
    theil_sen_slope_ci90,
)
from engine.domain.math.training_load import (
    OutlierCheckResult,
    calculate_effective_weight,
    calculate_fractional_volume,
    calculate_srpe_tl,
    detect_mad_outlier,
    is_effective_set,
)

__all__ = [
    "CusumStepResult",
    "E1RMEstimate",
    "HallEKFConfig",
    "HallEKFState",
    "HallEKFStepOutput",
    "KalmanFilterState",
    "KalmanStepOutput",
    "OutlierCheckResult",
    "PeltResult",
    "TheilSenResult",
    "bayesian_shrinkage_weight",
    "calculate_effective_weight",
    "calculate_fractional_volume",
    "calculate_srpe_tl",
    "cusum_step",
    "detect_mad_outlier",
    "detect_pelt_changepoints",
    "effective_energy_density",
    "estimate_set_e1rm",
    "forecast_hall_ekf_weight_kg",
    "forecast_weight_kg",
    "hall_ekf_daily_step",
    "init_hall_ekf_state",
    "init_kalman_state",
    "inverse_variance_smooth_e1rm",
    "is_effective_set",
    "kalman_daily_step",
    "median_and_mad",
    "modified_z_score",
    "run_lower_cusum",
    "shrunk_estimate",
    "theil_sen_slope_ci90",
    "to_energy_balance_state",
    "to_energy_balance_state_from_ekf",
]
