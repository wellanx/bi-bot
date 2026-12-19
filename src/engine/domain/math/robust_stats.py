"""Robust non-parametric statistics: Bayesian shrinkage, median/MAD, modified Z, Theil-Sen (T-03.3).

Covers ALG-002, ALG-004, NFR-004.
Zero NaN guarantee under missing data, constant series (MAD == 0), and small samples.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

MAD_NORMAL_CONSISTENCY = 1.4826
Z_90_TWO_SIDED = 1.6448536269514722  # Phi^{-1}(0.95) for two-sided 90% CI


@dataclass(frozen=True, slots=True)
class TheilSenResult:
    """Theil-Sen robust slope with non-parametric 90% confidence interval (ALG-002)."""

    slope: float
    intercept: float
    ci90_low: float
    ci90_high: float
    n_points: int


def bayesian_shrinkage_weight(n: int, kappa: float) -> float:
    """Compute Bayesian shrinkage weight w_j(n) = n / (n + kappa) (ALG-004)."""
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    if kappa <= 0.0 or not math.isfinite(kappa):
        raise ValueError(f"kappa must be finite and > 0, got {kappa}")
    if n == 0:
        return 0.0
    return float(n) / (float(n) + kappa)


def shrunk_estimate(
    individual_value: float,
    population_prior: float,
    n: int,
    kappa: float,
) -> float:
    """Blend individual estimate toward population prior via w_j(n) (ALG-004)."""
    w = bayesian_shrinkage_weight(n=n, kappa=kappa)
    return w * individual_value + (1.0 - w) * population_prior


def median_and_mad(values: Sequence[float]) -> tuple[float, float] | None:
    """Return (median, MAD) over finite observations, or None if empty (NFR-004)."""
    clean = [float(v) for v in values if math.isfinite(v)]
    if not clean:
        return None
    med = float(statistics.median(clean))
    mad = float(statistics.median(abs(v - med) for v in clean))
    return med, mad


def modified_z_score(
    observed: float,
    baseline: Sequence[float],
    epsilon: float,
) -> float | None:
    """Compute modified Z = (observed - median) / (1.4826 * MAD + epsilon) (ALG-004, NFR-004)."""
    if not math.isfinite(observed):
        return None
    if epsilon <= 0.0 or not math.isfinite(epsilon):
        raise ValueError(f"epsilon must be finite and > 0, got {epsilon}")
    stats = median_and_mad(baseline)
    if stats is None:
        return None
    med, mad = stats
    denom = MAD_NORMAL_CONSISTENCY * mad + epsilon
    return (observed - med) / denom


def theil_sen_slope_ci90(
    x: Sequence[float],
    y: Sequence[float],
) -> TheilSenResult | None:
    """Compute Theil-Sen median slope and Sen's non-parametric 90% CI (ALG-002, NFR-004)."""
    if len(x) != len(y):
        raise ValueError("x and y must have equal length")

    pairs = [
        (float(xi), float(yi))
        for xi, yi in zip(x, y, strict=True)
        if math.isfinite(xi) and math.isfinite(yi)
    ]
    n = len(pairs)
    if n < 2:
        return None

    slopes: list[float] = []
    for i in range(n):
        xi, yi = pairs[i]
        for j in range(i + 1, n):
            xj, yj = pairs[j]
            dx = xj - xi
            if dx != 0.0:
                slopes.append((yj - yi) / dx)

    if not slopes:
        return None

    slopes.sort()
    m = len(slopes)
    slope = float(statistics.median(slopes))
    intercept = float(statistics.median(yi - slope * xi for xi, yi in pairs))

    if n < 3 or m < 2:
        ci_low = slopes[0]
        ci_high = slopes[-1]
    else:
        # Sen's rank-based 90% CI
        c_alpha = Z_90_TWO_SIDED * math.sqrt(n * (n - 1) * (2 * n + 5) / 18.0)
        low_idx = max(0, min(m - 1, math.floor((m - c_alpha) / 2.0)))
        high_idx = max(0, min(m - 1, math.ceil((m + c_alpha) / 2.0) - 1))
        if high_idx < low_idx:
            high_idx = low_idx
        ci_low = slopes[low_idx]
        ci_high = slopes[high_idx]

    return TheilSenResult(
        slope=slope,
        intercept=intercept,
        ci90_low=ci_low,
        ci90_high=ci_high,
        n_points=n,
    )
