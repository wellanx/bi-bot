"""Baseline TDEE estimators (EWMA and static Mifflin x PAL) for Gate 6A/8B comparison (T-03.6)."""

from __future__ import annotations

import math
from collections.abc import Sequence

from engine.domain.models.observations import BiologicalSex, calculate_rmr_mifflin_st_jeor


def static_mifflin_pal_tdee(
    weight_kg: float,
    height_cm: float,
    age_years: int,
    sex: BiologicalSex,
    pal: float = 1.55,
) -> float:
    """Static baseline: Mifflin-St Jeor RMR multiplied by activity factor PAL."""
    if pal <= 0.0 or not math.isfinite(pal):
        raise ValueError(f"pal must be finite and > 0, got {pal!r}")
    return calculate_rmr_mifflin_st_jeor(weight_kg, height_cm, age_years, sex) * pal


def ewma_tdee_series(
    intakes_kcal: Sequence[float | None],
    weights_kg: Sequence[float | None],
    initial_tdee_prior_kcal: float,
    alpha: float = 0.15,
    window_days: int = 14,
    rho_eff: float = 7700.0,
) -> list[float]:
    """Compute EWMA-smoothed weight + rolling implied TDEE baseline series (T-03.6).

    Handles missing daily observations without hidden interpolation of raw values.
    """
    if len(intakes_kcal) != len(weights_kg):
        raise ValueError("intakes_kcal and weights_kg must have equal length")
    if not (0.0 < alpha <= 1.0):
        raise ValueError("alpha must be in (0, 1]")
    if window_days < 2:
        raise ValueError("window_days must be >= 2")

    ewma_weights: list[float | None] = []
    curr_ewma: float | None = None
    for w in weights_kg:
        if w is not None and math.isfinite(w):
            curr_ewma = w if curr_ewma is None else (alpha * w + (1.0 - alpha) * curr_ewma)
        ewma_weights.append(curr_ewma)

    estimates: list[float] = []
    last_tdee = initial_tdee_prior_kcal
    for t in range(len(weights_kg)):
        if t < window_days:
            estimates.append(last_tdee)
            continue
        w_now = ewma_weights[t]
        w_prev = ewma_weights[t - window_days]
        window_intakes = [
            float(u)
            for u in intakes_kcal[t - window_days : t]
            if u is not None and math.isfinite(u)
        ]
        if w_now is None or w_prev is None or len(window_intakes) < max(3, window_days // 2):
            estimates.append(last_tdee)
            continue
        mean_intake = sum(window_intakes) / len(window_intakes)
        delta_w_per_day = (w_now - w_prev) / float(window_days)
        implied = max(500.0, mean_intake - rho_eff * delta_w_per_day)
        last_tdee = implied
        estimates.append(implied)

    return estimates
