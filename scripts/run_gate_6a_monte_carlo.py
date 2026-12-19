"""CLI runner for Gate 6A Monte Carlo simulation (>= 1,000 profiles) (T-06.1)."""

from __future__ import annotations

from pathlib import Path

from validation.monte_carlo import render_monte_carlo_report, run_monte_carlo_gate_6a

REPO_ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = REPO_ROOT / "docs" / "validation" / "GATE_6A_MONTE_CARLO_REPORT.md"


def main() -> int:
    report = run_monte_carlo_gate_6a(n_profiles=1000, horizon_days=84, seed=42)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(render_monte_carlo_report(report), encoding="utf-8")
    print(
        f"Gate 6A Monte Carlo ({report.n_profiles} profiles): "
        f"MAE={report.kalman_mae_kcal} (EWMA={report.ewma_mae_kcal}, Static={report.static_mae_kcal}), "
        f"CI95={report.kalman_ci95_coverage:.2%}, Jitter={report.kalman_mean_jitter_kcal}, "
        f"SafetyViolations={report.safety_violations}, Status={'PASS' if report.all_gates_passed else 'FAIL'}"
    )
    return 0 if report.all_gates_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
