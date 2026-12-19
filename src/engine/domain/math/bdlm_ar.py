"""ALG-007: Bayesian Distributed Lag Model with AR(1) Residuals on First Differences + FDR (T-10.1).

Covers FR-016, ALG-007, AC-008, BR-009, BR-010, NFR-008, DT-003.
Pure domain math module (ADR-001: zero I/O, zero third-party or framework imports).

Model:
    dY_t = mu + sum_{l=0}^L beta_l * dX_{t-l} + Z_t^T b + eps_t
    eps_t = phi_1 * eps_{t-1} + w_t,   w_t ~ N(0, sigma_w^2)

Constraints enforced:
    - Phase-3 gate: >= 60 days history and >= 80% completeness (FR-016, BR-009)
    - First differences only, no hidden interpolation across gaps (SRS §1.3, BR-003)
    - Predictor budget p <= floor(n_eff / 15) (ALG-007)
    - Benjamini-Hochberg FDR control at q <= 0.10 (ALG-007, AC-008)
    - Strict associational phrasing checked by causal_lint (NFR-008, AC-008)
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from engine.domain.decisions.explainability import run_causal_lint

SQRT_2 = math.sqrt(2.0)


@dataclass(frozen=True, slots=True)
class FDRItemResult:
    """Single hypothesis result after Benjamini-Hochberg FDR adjustment."""

    index: int
    p_value: float
    q_value: float
    rejected: bool


@dataclass(frozen=True, slots=True)
class BDLMARResult:
    """Posterior summary of a first-differenced BDLM-AR(1) model for one factor -> outcome pair."""

    factor_name: str
    outcome_name: str
    eligible: bool
    ineligible_reason: str | None
    n_days: int
    completeness: float
    n_effective_obs: int
    lag_order: int
    phi_ar1: float
    residual_sigma: float
    lag_betas: tuple[float, ...]
    cumulative_beta: float
    cumulative_se: float
    ci95_low: float
    ci95_high: float
    z_stat: float
    p_value: float


@dataclass(frozen=True, slots=True)
class ObservationalHypothesisInsight:
    """FDR-screened observational insight strictly passing causal_lint (D10, AC-008)."""

    factor_name: str
    outcome_name: str
    cumulative_beta: float
    ci95_low: float
    ci95_high: float
    p_value: float
    q_value: float
    fdr_significant: bool
    summary_text: str
    causal_lint_passed: bool


def _two_sided_normal_p(z: float) -> float:
    if not math.isfinite(z):
        return 1.0
    return min(1.0, max(0.0, math.erfc(abs(z) / SQRT_2)))


def _solve_symmetric_pd(a: list[list[float]], b: list[float]) -> list[float]:
    """Solve A x = b for small symmetric positive-definite A via Gaussian elimination with pivoting."""
    n = len(b)
    aug = [a[i][:] + [b[i]] for i in range(n)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        pivot = aug[pivot_row][col]
        if abs(pivot) < 1e-12:
            raise ValueError("Singular matrix in BDLM-AR normal equations")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        inv_p = 1.0 / aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] *= inv_p
        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor != 0.0:
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def _invert_symmetric_pd(a: list[list[float]]) -> list[list[float]]:
    """Invert small p x p symmetric positive-definite matrix."""
    n = len(a)
    inv_cols: list[list[float]] = []
    for j in range(n):
        e = [1.0 if i == j else 0.0 for i in range(n)]
        inv_cols.append(_solve_symmetric_pd(a, e))
    return [[inv_cols[j][i] for j in range(n)] for i in range(n)]


def benjamini_hochberg_fdr(
    p_values: Sequence[float],
    q: float = 0.10,
) -> tuple[FDRItemResult, ...]:
    """Apply Benjamini-Hochberg step-up FDR procedure at level q (ALG-007, AC-008)."""
    if not (0.0 < q <= 1.0):
        raise ValueError(f"FDR q must be in (0, 1], got {q}")
    m = len(p_values)
    if m == 0:
        return ()

    for p in p_values:
        if not math.isfinite(p) or not (0.0 <= p <= 1.0):
            raise ValueError(f"Invalid p-value: {p!r}")

    order = sorted(range(m), key=lambda idx: p_values[idx])
    sorted_p = [p_values[idx] for idx in order]

    # Step-up adjusted q-values (monotone non-increasing from m down to 1)
    adj = [0.0] * m
    running_min = 1.0
    for rank_idx in range(m - 1, -1, -1):
        rank = rank_idx + 1
        raw_q = sorted_p[rank_idx] * m / rank
        running_min = min(running_min, raw_q)
        adj[rank_idx] = min(1.0, running_min)

    # Largest k such that p_(k) <= (k / m) * q
    max_k = -1
    for rank_idx, p_val in enumerate(sorted_p):
        if p_val <= ((rank_idx + 1) / m) * q:
            max_k = rank_idx

    results: list[FDRItemResult | None] = [None] * m
    for rank_idx, orig_idx in enumerate(order):
        results[orig_idx] = FDRItemResult(
            index=orig_idx,
            p_value=sorted_p[rank_idx],
            q_value=round(adj[rank_idx], 6),
            rejected=rank_idx <= max_k,
        )
    return tuple(r for r in results if r is not None)


def _fit_ridge_gls(
    rows_x: list[list[float]],
    ys: list[float],
    prior_precisions: list[float],
) -> tuple[list[float], list[list[float]], float]:
    """Bayesian conjugate Gaussian linear regression with diagonal prior precision Lambda_0."""
    n = len(ys)
    p = len(prior_precisions)
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p

    for row, y_val in zip(rows_x, ys, strict=True):
        for i in range(p):
            ri = row[i]
            xty[i] += ri * y_val
            for j in range(i, p):
                xtx[i][j] += ri * row[j]
    for i in range(p):
        for j in range(i):
            xtx[i][j] = xtx[j][i]

    # Initial ridge fit to estimate residual variance sigma^2
    a_init = [[xtx[i][j] + (prior_precisions[i] if i == j else 0.0) for j in range(p)] for i in range(p)]
    theta = _solve_symmetric_pd(a_init, xty)

    rss = 0.0
    for row, y_val in zip(rows_x, ys, strict=True):
        pred = sum(row[j] * theta[j] for j in range(p))
        diff = y_val - pred
        rss += diff * diff
    dof = max(1, n - p)
    sigma2 = max(rss / dof, 1e-8)

    # Posterior precision = (1/sigma^2) X^T X + Lambda_0
    inv_s2 = 1.0 / sigma2
    post_prec = [
        [inv_s2 * xtx[i][j] + (prior_precisions[i] if i == j else 0.0) for j in range(p)]
        for i in range(p)
    ]
    post_cov = _invert_symmetric_pd(post_prec)
    rhs = [inv_s2 * v for v in xty]
    post_mean = [sum(post_cov[i][j] * rhs[j] for j in range(p)) for i in range(p)]
    return post_mean, post_cov, math.sqrt(sigma2)


def fit_bdlm_ar_first_differences(
    x_series: Sequence[float | None],
    y_series: Sequence[float | None],
    factor_name: str,
    outcome_name: str,
    covariates: Sequence[Sequence[float | None]] = (),
    max_lag: int = 2,
    prior_slope_std: float = 2.0,
    min_days: int = 60,
    min_completeness: float = 0.80,
) -> BDLMARResult:
    """Fit first-differenced BDLM-AR(1) model obeying FR-016 and ALG-007 constraints."""
    if len(x_series) != len(y_series):
        raise ValueError("x_series and y_series must have equal length")
    for cov in covariates:
        if len(cov) != len(y_series):
            raise ValueError("Every covariate series must match y_series length")
    if max_lag < 0:
        raise ValueError("max_lag must be >= 0")

    n_days = len(y_series)
    valid_days = sum(
        1
        for x, y in zip(x_series, y_series, strict=True)
        if x is not None and y is not None and math.isfinite(x) and math.isfinite(y)
    )
    completeness = (valid_days / n_days) if n_days > 0 else 0.0

    def _ineligible(reason: str) -> BDLMARResult:
        return BDLMARResult(
            factor_name=factor_name,
            outcome_name=outcome_name,
            eligible=False,
            ineligible_reason=reason,
            n_days=n_days,
            completeness=round(completeness, 4),
            n_effective_obs=0,
            lag_order=0,
            phi_ar1=0.0,
            residual_sigma=0.0,
            lag_betas=(),
            cumulative_beta=0.0,
            cumulative_se=0.0,
            ci95_low=0.0,
            ci95_high=0.0,
            z_stat=0.0,
            p_value=1.0,
        )

    if n_days < min_days:
        return _ineligible(f"insufficient_history_days:{n_days}<{min_days}")
    if completeness < min_completeness:
        return _ineligible(f"insufficient_completeness:{completeness:.2f}<{min_completeness:.2f}")

    # First differences without interpolation across missing gaps
    dx: list[float | None] = [None] * n_days
    dy: list[float | None] = [None] * n_days
    for t in range(1, n_days):
        if (
            x_series[t] is not None
            and x_series[t - 1] is not None
            and math.isfinite(x_series[t])
            and math.isfinite(x_series[t - 1])
        ):
            dx[t] = x_series[t] - x_series[t - 1]
        if (
            y_series[t] is not None
            and y_series[t - 1] is not None
            and math.isfinite(y_series[t])
            and math.isfinite(y_series[t - 1])
        ):
            dy[t] = y_series[t] - y_series[t - 1]

    # Select lag order respecting p <= floor(n_eff / 15) (ALG-007)
    n_cov = len(covariates)
    chosen_lag = max_lag
    design_rows: list[list[float]] = []
    target_ys: list[float] = []
    time_indices: list[int] = []

    while chosen_lag >= 0:
        rows_tmp: list[list[float]] = []
        ys_tmp: list[float] = []
        idx_tmp: list[int] = []
        for t in range(1 + chosen_lag, n_days):
            if dy[t] is None:
                continue
            lags = [dx[t - l] for l in range(chosen_lag + 1)]
            if any(v is None for v in lags):
                continue
            cov_vals = [cov[t] for cov in covariates]
            if any(v is None or not math.isfinite(v) for v in cov_vals):
                continue
            # [1.0 (intercept), dX_t, ..., dX_{t-L}, Z_t...]
            rows_tmp.append(
                [1.0]
                + [float(v) for v in lags if v is not None]
                + [float(v) for v in cov_vals if v is not None]
            )
            ys_tmp.append(float(dy[t]))
            idx_tmp.append(t)

        # Predictors count excludes intercept: (chosen_lag + 1) + n_cov <= floor(n_eff / 15)
        n_predictors = (chosen_lag + 1) + n_cov
        if len(ys_tmp) >= 15 * n_predictors and len(ys_tmp) >= 20:
            design_rows = rows_tmp
            target_ys = ys_tmp
            time_indices = idx_tmp
            break
        chosen_lag -= 1

    if chosen_lag < 0 or not design_rows:
        return _ineligible("predictor_budget_p_gt_n_div_15")

    n_eff = len(target_ys)
    p_dim = len(design_rows[0])
    # Weak prior on intercept, Gaussian shrinkage prior on distributed lag slopes and covariates
    slope_prec = 1.0 / (prior_slope_std * prior_slope_std)
    prior_prec = [1e-4] + [slope_prec] * (p_dim - 1)

    # Step 1: initial fit to estimate AR(1) autocorrelation phi_1 on consecutive residuals
    theta, post_cov, resid_sigma = _fit_ridge_gls(design_rows, target_ys, prior_prec)
    phi = 0.0

    # Iterated Cochrane-Orcutt whitening (3 iterations)
    for _ in range(3):
        resids = [
            target_ys[i] - sum(design_rows[i][j] * theta[j] for j in range(p_dim))
            for i in range(n_eff)
        ]
        num = 0.0
        den = 0.0
        for i in range(1, n_eff):
            if time_indices[i] == time_indices[i - 1] + 1:
                num += resids[i] * resids[i - 1]
                den += resids[i - 1] * resids[i - 1]
        phi = max(-0.90, min(0.90, (num / den) if den > 1e-12 else 0.0))

        # Prais-Winsten / Cochrane-Orcutt transform
        w_scale = math.sqrt(max(1e-6, 1.0 - phi * phi))
        x_white: list[list[float]] = []
        y_white: list[float] = []
        for i in range(n_eff):
            if i > 0 and time_indices[i] == time_indices[i - 1] + 1:
                x_white.append(
                    [design_rows[i][j] - phi * design_rows[i - 1][j] for j in range(p_dim)]
                )
                y_white.append(target_ys[i] - phi * target_ys[i - 1])
            else:
                x_white.append([w_scale * design_rows[i][j] for j in range(p_dim)])
                y_white.append(w_scale * target_ys[i])

        theta, post_cov, resid_sigma = _fit_ridge_gls(x_white, y_white, prior_prec)

    lag_slice = range(1, 1 + chosen_lag + 1)
    lag_betas = tuple(round(theta[j], 6) for j in lag_slice)
    cum_beta = sum(theta[j] for j in lag_slice)

    # Exact variance of cumulative lag effect c^T Sigma c where c_j = 1 for lag indices
    cum_var = 0.0
    for i in lag_slice:
        for j in lag_slice:
            cum_var += post_cov[i][j]
    cum_se = math.sqrt(max(cum_var, 1e-12))

    z_stat = cum_beta / cum_se
    p_val = _two_sided_normal_p(z_stat)
    ci_low = cum_beta - 1.96 * cum_se
    ci_high = cum_beta + 1.96 * cum_se

    return BDLMARResult(
        factor_name=factor_name,
        outcome_name=outcome_name,
        eligible=True,
        ineligible_reason=None,
        n_days=n_days,
        completeness=round(completeness, 4),
        n_effective_obs=n_eff,
        lag_order=chosen_lag,
        phi_ar1=round(phi, 4),
        residual_sigma=round(resid_sigma, 5),
        lag_betas=lag_betas,
        cumulative_beta=round(cum_beta, 6),
        cumulative_se=round(cum_se, 6),
        ci95_low=round(ci_low, 6),
        ci95_high=round(ci_high, 6),
        z_stat=round(z_stat, 4),
        p_value=round(p_val, 6),
    )


def screen_nof1_hypotheses(
    candidates: Sequence[tuple[str, str, Sequence[float | None], Sequence[float | None]]],
    q_fdr: float = 0.10,
    max_lag: int = 2,
    min_days: int = 60,
    min_completeness: float = 0.80,
) -> tuple[ObservationalHypothesisInsight, ...]:
    """Run BDLM-AR across multiple candidate pairs, apply BH-FDR, and lint observational copy (D10)."""
    fitted = [
        fit_bdlm_ar_first_differences(
            x_series=x_s,
            y_series=y_s,
            factor_name=f_name,
            outcome_name=o_name,
            max_lag=max_lag,
            min_days=min_days,
            min_completeness=min_completeness,
        )
        for f_name, o_name, x_s, y_s in candidates
    ]

    eligible_indices = [i for i, r in enumerate(fitted) if r.eligible]
    if not eligible_indices:
        return ()

    fdr_res = benjamini_hochberg_fdr([fitted[i].p_value for i in eligible_indices], q=q_fdr)
    insights: list[ObservationalHypothesisInsight] = []

    for fdr_item, orig_idx in zip(fdr_res, eligible_indices, strict=True):
        r = fitted[orig_idx]
        direction = "положительная" if r.cumulative_beta >= 0.0 else "отрицательная"
        if fdr_item.rejected:
            text = (
                f"в наблюдательных данных за {r.n_days} дн. прослеживается {direction} связь "
                f"между изменением «{r.factor_name}» и «{r.outcome_name}» "
                f"(суммарный коэффициент {r.cumulative_beta:+.3f}, 95% ДИ [{r.ci95_low:+.3f}; {r.ci95_high:+.3f}], "
                f"q={fdr_item.q_value:.3f}); для проверки гипотезы рекомендуется однофакторный n-of-1 микроэксперимент"
            )
        else:
            text = (
                f"в наблюдательных данных за {r.n_days} дн. устойчивая связь между изменением "
                f"«{r.factor_name}» и «{r.outcome_name}» не подтверждена после поправки fdr "
                f"(q={fdr_item.q_value:.3f})"
            )

        lint = run_causal_lint(text)
        insights.append(
            ObservationalHypothesisInsight(
                factor_name=r.factor_name,
                outcome_name=r.outcome_name,
                cumulative_beta=r.cumulative_beta,
                ci95_low=r.ci95_low,
                ci95_high=r.ci95_high,
                p_value=r.p_value,
                q_value=fdr_item.q_value,
                fdr_significant=fdr_item.rejected,
                summary_text=text,
                causal_lint_passed=lint.passed,
            )
        )

    return tuple(insights)
