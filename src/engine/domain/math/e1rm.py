"""ALG-002: Piecewise e1RM +/- sigma estimation and inverse-variance smoothing (T-03.2).

Covers FR-007, ALG-002, BR-004, SC-11.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.observations import QCStatus


@dataclass(frozen=True, slots=True)
class E1RMEstimate:
    """Point estimate and standard error for estimated 1RM."""

    mean_kg: float
    sigma_kg: float
    r_total: float


def estimate_set_e1rm(
    effective_weight_kg: float,
    reps: int,
    rir: float | None,
    is_anchor: bool,
    config: AlgorithmVersionSet,
    qc_status: QCStatus = QCStatus.VALID,
) -> E1RMEstimate | None:
    """Compute piecewise e1RM +/- sigma strictly within BR-004 validity bounds.

    Returns None when the set is not an anchor, has missing RIR, is quarantined/rejected,
    or violates 1 <= reps <= 10, RIR <= 3, or r_tot <= 12.
    """
    if not is_anchor:
        return None
    if qc_status in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}:
        return None
    if rir is None:
        return None
    if effective_weight_kg <= 0.0 or not math.isfinite(effective_weight_kg):
        return None

    min_reps = config.intval("alg002.e1rm_min_reps")
    max_reps = config.intval("alg002.e1rm_max_reps")
    max_rir = config.val("alg002.e1rm_max_rir")
    max_rtot = config.val("alg002.e1rm_max_rtot")

    if not (min_reps <= reps <= max_reps):
        return None
    if not (0.0 <= rir <= max_rir):
        return None

    r_tot = float(reps) + float(rir)
    if r_tot > max_rtot:
        return None

    if r_tot == 1.0:
        e1rm = effective_weight_kg
    else:
        e1rm = effective_weight_kg * (1.0 + r_tot / 30.0)

    sigma_rir = (
        config.val("alg002.sigma_rir_failure")
        if rir == 0.0
        else config.val("alg002.sigma_rir_non_failure")
    )
    sigma_eq = config.val("alg002.sigma_eq_per_rep_above_1") * float(reps - 1)
    variance = ((effective_weight_kg / 30.0) * sigma_rir) ** 2 + (sigma_eq * e1rm) ** 2
    sigma = math.sqrt(variance)

    return E1RMEstimate(mean_kg=e1rm, sigma_kg=sigma, r_total=r_tot)


def inverse_variance_smooth_e1rm(
    estimates: Sequence[E1RMEstimate],
    min_sigma_floor: float = 1e-6,
) -> E1RMEstimate | None:
    """Combine multiple e1RM estimates using 1 / sigma^2 inverse-variance weights (ALG-002)."""
    if not estimates:
        return None

    weight_sum = 0.0
    weighted_mean_sum = 0.0
    weighted_rtot_sum = 0.0

    for est in estimates:
        sigma = max(est.sigma_kg, min_sigma_floor)
        w = 1.0 / (sigma * sigma)
        weight_sum += w
        weighted_mean_sum += w * est.mean_kg
        weighted_rtot_sum += w * est.r_total

    combined_mean = weighted_mean_sum / weight_sum
    combined_sigma = math.sqrt(1.0 / weight_sum)
    combined_rtot = weighted_rtot_sum / weight_sum
    return E1RMEstimate(
        mean_kg=combined_mean,
        sigma_kg=combined_sigma,
        r_total=combined_rtot,
    )
