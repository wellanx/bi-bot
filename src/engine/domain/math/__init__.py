"""Pure mathematical core (EP-03: ALG-001 through ALG-006)."""

from engine.domain.math.training_load import (
    OutlierCheckResult,
    calculate_effective_weight,
    calculate_fractional_volume,
    calculate_srpe_tl,
    detect_mad_outlier,
    is_effective_set,
)

__all__ = [
    "OutlierCheckResult",
    "calculate_effective_weight",
    "calculate_fractional_volume",
    "calculate_srpe_tl",
    "detect_mad_outlier",
    "is_effective_set",
]
