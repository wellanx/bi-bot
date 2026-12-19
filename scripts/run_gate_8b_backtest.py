#!/usr/bin/env python3
"""Run Gate 8B expanding-window backtest and write docs/validation/GATE_8B_BACKTEST_REPORT.md."""

from __future__ import annotations

import sys
from pathlib import Path

from validation.backtest_8b import (
    generate_benchmark_diaries,
    render_gate_8b_markdown,
    run_expanding_window_backtest,
)


def main() -> int:
    diaries = generate_benchmark_diaries(n_diaries=24, horizon_days=91, seed=2026)
    summary = run_expanding_window_backtest(diaries)
    report_path = Path(__file__).resolve().parents[1] / "docs" / "validation" / "GATE_8B_BACKTEST_REPORT.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_gate_8b_markdown(summary), encoding="utf-8")
    print(
        f"Gate 8B: status={'PASS' if summary.passed else 'FAIL'} | "
        f"kalman_mae_28d={summary.kalman_mae_28d_kg:.4f}kg | "
        f"static_mae_28d={summary.static_mae_28d_kg:.4f}kg | "
        f"improvement={summary.improvement_vs_static_pct:.2f}% | "
        f"false_deload={summary.false_deload_rate_pct:.2f}% | "
        f"lookahead_violations={summary.lookahead_violations}"
    )
    return 0 if summary.passed else 1


if __name__ == "__main__":
    sys.exit(main())
