"""Validation metrics for Gate 6A Monte Carlo and Gate 8B Backtesting (T-03.6).

Implements MAE, RMSE, daily Jitter, empirical CI Coverage, and closed-form Gaussian CRPS.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

SQRT_2 = math.sqrt(2.0)
SQRT_2PI = math.sqrt(2.0 * math.pi)
INV_SQRT_PI = 1.0 / math.sqrt(math.pi)


def _norm_pdf(z: float) -> float:
    return math.exp(-0.5 * z * z) / SQRT_2PI


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / SQRT_2))


def mae(y_true: Sequence[float], y_pred: Sequence[float]) -> float:
    """Mean Absolute Error."""
    if len(y_true) != len(y_pred) or not y_true:
        raise ValueError("y_true and y_pred must be non-empty and equal length")
    return sum(abs(a - b) for a, b in zip(y_true, y_pred, strict=True)) / len(y_true)


def rmse(y_true: Sequence[float], y_pred: Sequence[float]) -> float:
    """Root Mean Squared Error."""
    if len(y_true) != len(y_pred) or not y_true:
        raise ValueError("y_true and y_pred must be non-empty and equal length")
    mse = sum((a - b) ** 2 for a, b in zip(y_true, y_pred, strict=True)) / len(y_true)
    return math.sqrt(mse)


def jitter(series: Sequence[float]) -> float:
    """Mean absolute day-to-day step |x_t - x_{t-1}| (AC-006)."""
    if len(series) < 2:
        return 0.0
    diffs = [abs(series[i] - series[i - 1]) for i in range(1, len(series))]
    return sum(diffs) / len(diffs)


def ci_coverage(
    y_true: Sequence[float],
    means: Sequence[float],
    sigmas: Sequence[float],
    z_critical: float = 1.96,
) -> float:
    """Empirical fraction of true values falling within mean +/- z_critical * sigma (AC-001)."""
    if not (len(y_true) == len(means) == len(sigmas)) or not y_true:
        raise ValueError("y_true, means, and sigmas must be non-empty and equal length")
    covered = sum(
        1
        for y, mu, sig in zip(y_true, means, sigmas, strict=True)
        if abs(y - mu) <= z_critical * max(sig, 0.0)
    )
    return covered / len(y_true)


def gaussian_crps(y_true: float, mean: float, sigma: float) -> float:
    """Exact closed-form Continuous Ranked Probability Score for N(mean, sigma^2)."""
    if sigma < 0.0 or not math.isfinite(sigma):
        raise ValueError(f"sigma must be finite and >= 0, got {sigma!r}")
    if sigma == 0.0:
        return abs(y_true - mean)
    z = (y_true - mean) / sigma
    return sigma * (z * (2.0 * _norm_cdf(z) - 1.0) + 2.0 * _norm_pdf(z) - INV_SQRT_PI)


def mean_gaussian_crps(
    y_true: Sequence[float],
    means: Sequence[float],
    sigmas: Sequence[float],
) -> float:
    """Average closed-form Gaussian CRPS over a sequence of probabilistic forecasts."""
    if not (len(y_true) == len(means) == len(sigmas)) or not y_true:
        raise ValueError("y_true, means, and sigmas must be non-empty and equal length")
    total = sum(
        gaussian_crps(y, mu, sig) for y, mu, sig in zip(y_true, means, sigmas, strict=True)
    )
    return total / len(y_true)
