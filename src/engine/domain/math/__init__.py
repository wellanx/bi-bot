"""Pure mathematical core (EP-03: ALG-001 through ALG-006)."""

from engine.domain.math.e1rm import (
    E1RMEstimate,
    estimate_set_e1rm,
    inverse_variance_smooth_e1rm,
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
    "E1RMEstimate",
    "OutlierCheckResult",
    "TheilSenResult",
    "bayesian_shrinkage_weight",
    "calculate_effective_weight",
    "calculate_fractional_volume",
    "calculate_srpe_tl",
    "detect_mad_outlier",
    "estimate_set_e1rm",
    "inverse_variance_smooth_e1rm",
    "is_effective_set",
    "median_and_mad",
    "modified_z_score",
    "shrunk_estimate",
    "theil_sen_slope_ci90",
]
