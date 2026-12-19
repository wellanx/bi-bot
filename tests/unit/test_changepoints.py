"""Unit tests for ALG-005 lower CUSUM and PELT BIC changepoint detection (T-03.4)."""

from __future__ import annotations

import unittest

from engine.domain.config import build_default_v1_0_0
from engine.domain.math.changepoints import (
    cusum_step,
    detect_pelt_changepoints,
    run_lower_cusum,
)
from tests.markers import pytest


@pytest.mark.req("FR-011", "NFR-004")
class TestChangePointsALG005(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()

    def test_lower_cusum_triggers_on_sustained_drop_and_ignores_noise(self) -> None:
        # Normal oscillation around 0 -> stays well below h_c = 3.5
        stable = run_lower_cusum([0.2, -0.3, 0.4, -0.2, 0.1, -0.4], self.cfg)
        self.assertTrue(all(not s.alarm for s in stable))

        # Sustained negative shift z = -1.5 -> each step adds (0 - (-1.5)) - 0.5 = +1.0
        # After 4 steps C_t^- = 4.0 > 3.5 -> alarm!
        declining = run_lower_cusum([-1.5, -1.5, -1.5, -1.5], self.cfg)
        self.assertFalse(declining[2].alarm)
        self.assertAlmostEqual(declining[2].c_neg, 3.0)
        self.assertTrue(declining[3].alarm)
        self.assertAlmostEqual(declining[3].c_neg, 4.0)

        # Single step validation
        with self.assertRaises(ValueError):
            cusum_step(-0.1, 0.0, self.cfg)

    def test_pelt_detects_clear_regime_shift_and_ignores_flat_series(self) -> None:
        # Flat series with small noise -> no changepoints
        flat = [100.0, 100.2, 99.8, 100.1, 99.9, 100.0, 100.2, 99.8, 100.1, 100.0]
        res_flat = detect_pelt_changepoints(flat, self.cfg, min_size=3)
        self.assertEqual(res_flat.changepoints, ())

        # Clear step shift at index 8 (from ~100 to ~115)
        shifted = [
            100.0, 100.3, 99.7, 100.1, 99.9, 100.2, 99.8, 100.0,
            115.0, 115.2, 114.8, 115.1, 114.9, 115.0, 115.3, 114.7,
        ]
        res_shift = detect_pelt_changepoints(shifted, self.cfg, min_size=3)
        self.assertEqual(res_shift.changepoints, (8,))

        # Short series -> no crash, empty changepoints
        short_res = detect_pelt_changepoints([100.0, 101.0, 102.0], self.cfg, min_size=3)
        self.assertEqual(short_res.changepoints, ())


if __name__ == "__main__":
    unittest.main()
