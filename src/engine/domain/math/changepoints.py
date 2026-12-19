"""ALG-005: Lower CUSUM fatigue detector and PELT BIC changepoint detector (T-03.4).

Covers FR-011, ALG-005, AQ-003, NFR-004.
Uses ``ruptures`` when installed (AQ-003) and an exact pruned L2 PELT DP solver otherwise.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from engine.domain.config import AlgorithmVersionSet
from engine.domain.math.robust_stats import MAD_NORMAL_CONSISTENCY, median_and_mad


@dataclass(frozen=True, slots=True)
class CusumStepResult:
    """Single step output of the lower-sided CUSUM detector (ALG-005)."""

    c_neg: float
    alarm: bool


@dataclass(frozen=True, slots=True)
class PeltResult:
    """Output of PELT L2 changepoint detection with BIC penalty (ALG-005)."""

    changepoints: tuple[int, ...]
    penalty: float
    backend: str


def cusum_step(
    prev_c_neg: float,
    z_value: float,
    config: AlgorithmVersionSet,
    mu_0: float = 0.0,
) -> CusumStepResult:
    """Advance lower-sided CUSUM: C_t^- = max(0, C_{t-1}^- + (mu_0 - z_t) - k_c)."""
    if prev_c_neg < 0.0 or not math.isfinite(prev_c_neg):
        raise ValueError(f"prev_c_neg must be finite and >= 0, got {prev_c_neg!r}")
    if not math.isfinite(z_value):
        raise ValueError(f"z_value must be finite, got {z_value!r}")

    k_c = config.val("alg005.cusum_k")
    h_c = config.val("alg005.cusum_h")
    c_neg = max(0.0, prev_c_neg + (mu_0 - z_value) - k_c)
    return CusumStepResult(c_neg=c_neg, alarm=c_neg > h_c)


def run_lower_cusum(
    z_values: Sequence[float],
    config: AlgorithmVersionSet,
    mu_0: float = 0.0,
) -> tuple[CusumStepResult, ...]:
    """Run lower-sided CUSUM over a sequence of standardized e1RM residuals."""
    results: list[CusumStepResult] = []
    c_prev = 0.0
    for z in z_values:
        step = cusum_step(c_prev, float(z), config=config, mu_0=mu_0)
        results.append(step)
        c_prev = step.c_neg
    return tuple(results)


def _estimate_noise_variance(values: Sequence[float]) -> float:
    """Robust scale estimate from first differences for scale-invariant BIC L2 penalty."""
    if len(values) < 2:
        return 1.0
    diffs = [values[i] - values[i - 1] for i in range(1, len(values))]
    stats = median_and_mad(diffs)
    if stats is not None and stats[1] > 0.0:
        sigma_diff = MAD_NORMAL_CONSISTENCY * stats[1]
        sigma = sigma_diff / math.sqrt(2.0)
        if sigma > 1e-6:
            return sigma * sigma
    # Fallback to sample variance of series
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / max(len(values) - 1, 1)
    return max(var, 1e-6)


def _pelt_l2_exact(values: Sequence[float], penalty: float, min_size: int) -> tuple[int, ...]:
    """Exact pruned dynamic-programming PELT solver for L2 mean-shift cost (Killick 2012)."""
    n = len(values)
    if n < 2 * min_size:
        return ()

    # Prefix sums for O(1) segment L2 cost: sum((x - mean)^2) = sum(x^2) - (sum(x))^2 / len
    prefix_sum = [0.0] * (n + 1)
    prefix_sq = [0.0] * (n + 1)
    for i, v in enumerate(values, start=1):
        prefix_sum[i] = prefix_sum[i - 1] + v
        prefix_sq[i] = prefix_sq[i - 1] + v * v

    def seg_cost(start: int, end: int) -> float:
        length = end - start
        s1 = prefix_sum[end] - prefix_sum[start]
        s2 = prefix_sq[end] - prefix_sq[start]
        cost = s2 - (s1 * s1) / length
        return max(0.0, cost)

    f_cost = [math.inf] * (n + 1)
    f_cost[0] = -penalty
    prev_cp = [0] * (n + 1)
    candidates: list[int] = [0]

    for t in range(min_size, n + 1):
        best_val = math.inf
        best_tau = 0
        # Evaluate admissible candidates tau <= t - min_size
        scored: list[tuple[int, float]] = []
        for tau in candidates:
            if t - tau < min_size:
                continue
            val = f_cost[tau] + seg_cost(tau, t) + penalty
            scored.append((tau, val))
            if val < best_val:
                best_val = val
                best_tau = tau

        f_cost[t] = best_val
        prev_cp[t] = best_tau

        # PELT pruning: retain tau if f_cost[tau] + seg_cost(tau, t) <= f_cost[t]
        next_candidates: list[int] = []
        for tau in candidates:
            if t - tau < min_size:
                next_candidates.append(tau)
            elif f_cost[tau] + seg_cost(tau, t) <= best_val + 1e-12:
                next_candidates.append(tau)
        if t >= min_size:
            next_candidates.append(t)
        candidates = next_candidates

    # Backtrack internal changepoints
    cps: list[int] = []
    curr = n
    while curr > 0:
        tau = prev_cp[curr]
        if tau > 0:
            cps.append(tau)
        curr = tau
    cps.reverse()
    return tuple(cps)


def detect_pelt_changepoints(
    values: Sequence[float],
    config: AlgorithmVersionSet,
    min_size: int = 3,
) -> PeltResult:
    """Detect mean-shift changepoints via PELT with BIC penalty 2*ln(n)*sigma^2 (ALG-005)."""
    clean = [float(v) for v in values if math.isfinite(v)]
    n = len(clean)
    if n < 2 * min_size:
        return PeltResult(changepoints=(), penalty=0.0, backend="insufficient_data")

    bic_mult = config.val("alg005.pelt_bic_multiplier")
    sigma_sq = _estimate_noise_variance(clean)
    penalty = bic_mult * math.log(n) * sigma_sq

    try:
        import numpy as np  # type: ignore[import-not-found]
        import ruptures as rpt  # type: ignore[import-not-found]

        arr = np.asarray(clean, dtype=float)
        algo = rpt.Pelt(model="l2", min_size=min_size, jump=1).fit(arr)
        raw_bkps = algo.predict(pen=penalty)
        internal = tuple(int(cp) for cp in raw_bkps if 0 < int(cp) < n)
        return PeltResult(changepoints=internal, penalty=penalty, backend="ruptures")
    except ModuleNotFoundError:
        internal = _pelt_l2_exact(clean, penalty=penalty, min_size=min_size)
        return PeltResult(changepoints=internal, penalty=penalty, backend="exact_dp")
