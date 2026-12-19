"""Validation suites: baselines, metrics, Monte Carlo (Gate 6A), and backtesting (Gate 8B)."""

from validation.baselines import ewma_tdee_series, static_mifflin_pal_tdee
from validation.metrics import ci_coverage, gaussian_crps, jitter, mae, mean_gaussian_crps, rmse

__all__ = [
    "ci_coverage",
    "ewma_tdee_series",
    "gaussian_crps",
    "jitter",
    "mae",
    "mean_gaussian_crps",
    "rmse",
    "static_mifflin_pal_tdee",
]
