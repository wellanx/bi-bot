"""Unit tests for ALG-001 training load and >4 MAD outlier detection (T-03.1)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.domain.catalog import load_canonical_catalog
from engine.domain.config import build_default_v1_0_0
from engine.domain.math.training_load import (
    calculate_effective_weight,
    calculate_fractional_volume,
    calculate_srpe_tl,
    detect_mad_outlier,
    is_effective_set,
)
from engine.domain.models.observations import QCStatus, WorkoutSetObs
from tests.markers import pytest


def _make_set(
    exercise_code: str,
    weight: float = 100.0,
    reps: int = 8,
    rir: float | None = 2.0,
    qc: QCStatus = QCStatus.VALID,
) -> WorkoutSetObs:
    return WorkoutSetObs(
        set_id=uuid4(),
        session_id=uuid4(),
        athlete_id=uuid4(),
        obs_date=date(2026, 12, 18),
        recorded_at=datetime(2026, 12, 18, 10, 0, tzinfo=UTC),
        exercise_code=exercise_code,
        set_order=1,
        external_weight_kg=weight,
        reps=reps,
        rir=rir,
        qc_status=qc,
    )


class TestTrainingLoadALG001(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.catalog = load_canonical_catalog()

    @pytest.mark.req("FR-002")
    def test_effective_weight_streetlifting_sc24(self) -> None:
        # SC-24: bodyweight drops from 80 to 76 kg on weighted pull-up (k_bw = 0.95)
        pull_up = self.catalog.get("weighted_pull_up")
        assert pull_up is not None
        w_eff_80 = calculate_effective_weight(20.0, 80.0, pull_up.k_bw)
        w_eff_76 = calculate_effective_weight(20.0, 76.0, pull_up.k_bw)
        self.assertAlmostEqual(w_eff_80, 96.0)
        self.assertAlmostEqual(w_eff_76, 92.2)
        self.assertAlmostEqual(w_eff_80 - w_eff_76, 3.8)

    @pytest.mark.req("FR-002", "BR-005")
    def test_warmup_filter_sc11_and_fractional_volume(self) -> None:
        # SC-11: RIR=5 without >=65% 1RM is filtered out as warmup
        warmup_set = _make_set("barbell_bench_press", weight=40.0, reps=10, rir=5.0)
        self.assertFalse(is_effective_set(warmup_set, self.cfg, relative_intensity=0.40))
        # Even if RIR=5, >=65% 1RM counts as effective per ALG-001
        self.assertTrue(is_effective_set(warmup_set, self.cfg, relative_intensity=0.70))

        # Working bench press (3 sets) + overhead triceps extension (2 sets)
        sets = [
            warmup_set,
            _make_set("barbell_bench_press", weight=80.0, reps=8, rir=2.0),
            _make_set("barbell_bench_press", weight=80.0, reps=8, rir=2.0),
            _make_set("barbell_bench_press", weight=80.0, reps=8, rir=1.0),
            _make_set("overhead_triceps_extension", weight=25.0, reps=12, rir=1.0),
            _make_set("overhead_triceps_extension", weight=25.0, reps=12, rir=1.0),
            # Quarantined set excluded
            _make_set(
                "barbell_bench_press",
                weight=500.0,
                reps=5,
                rir=2.0,
                qc=QCStatus.QUARANTINED_OUTLIER,
            ),
        ]
        vol = calculate_fractional_volume(sets, self.catalog, self.cfg)
        self.assertAlmostEqual(vol["pectorals"], 3.0)
        self.assertAlmostEqual(vol["anterior_delts"], 1.5)
        # Triceps: 3 * 0.5 (bench) + 2 * 1.0 (overhead extension) = 3.5
        self.assertAlmostEqual(vol["triceps"], 3.5)
        self.assertAlmostEqual(vol["triceps_long_head"], 2.0)

    @pytest.mark.req("FR-002")
    def test_srpe_tl(self) -> None:
        self.assertAlmostEqual(calculate_srpe_tl(8.0, 60.0), 480.0)
        with self.assertRaises(ValueError):
            calculate_srpe_tl(11.0, 60.0)

    @pytest.mark.req("FR-002", "BR-003", "NFR-004")
    def test_mad_outlier_detector_sc09_and_zero_mad_safety(self) -> None:
        # Normal history with natural variance
        history = [80.0, 80.2, 79.9, 80.1, 80.3, 79.8, 80.0]
        normal = detect_mad_outlier(80.4, history, self.cfg)
        self.assertFalse(normal.is_outlier)
        self.assertEqual(normal.recommended_qc_status, QCStatus.VALID)

        # Extreme typo (SC-09): 800 kg instead of 80 kg
        typo = detect_mad_outlier(800.0, history, self.cfg)
        self.assertTrue(typo.is_outlier)
        self.assertEqual(typo.recommended_qc_status, QCStatus.QUARANTINED_OUTLIER)

        # NFR-004: MAD == 0 must never crash or produce NaN
        const_history = [80.0, 80.0, 80.0, 80.0, 80.0]
        same = detect_mad_outlier(80.0, const_history, self.cfg)
        self.assertFalse(same.is_outlier)
        self.assertEqual(same.modified_z, 0.0)

        spike = detect_mad_outlier(120.0, const_history, self.cfg)
        self.assertTrue(spike.is_outlier)
        self.assertEqual(spike.recommended_qc_status, QCStatus.QUARANTINED_OUTLIER)


if __name__ == "__main__":
    unittest.main()
