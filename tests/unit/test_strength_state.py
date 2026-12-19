"""Unit tests for M2 two-tier strength state evaluator (T-04.1)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from engine.domain.catalog import load_canonical_catalog
from engine.domain.config import build_default_v1_0_0
from engine.domain.models.observations import (
    CardioModality,
    CardioSessionObs,
    DailyBodyweightObs,
    WorkoutSessionObs,
    WorkoutSetObs,
)
from engine.domain.services.strength_state import AnchorSeriesConfig, evaluate_strength_domain_state
from tests.markers import pytest


def _ts(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 18, 0, tzinfo=UTC)


@pytest.mark.req("FR-007", "BR-004", "BR-005")
class TestStrengthDomainState(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.catalog = load_canonical_catalog()
        self.aid = uuid4()

    def test_anchor_epoch_isolation_sc14_and_accessory_separation(self) -> None:
        start = date(2026, 10, 1)
        epoch_start = start + timedelta(days=21)
        sessions: list[WorkoutSessionObs] = []

        # 6 weekly sessions: first 3 before new anchor epoch (old weights ~100kg),
        # next 3 inside new anchor epoch (120, 122.5, 125 kg)
        for week in range(6):
            d = start + timedelta(days=week * 7)
            sid = uuid4()
            squat_w = 100.0 if week < 3 else 120.0 + (week - 3) * 2.5
            sets = (
                WorkoutSetObs(
                    uuid4(), sid, self.aid, d, _ts(d), "barbell_back_squat", 1, squat_w, 5, 2.0, True
                ),
                WorkoutSetObs(
                    uuid4(), sid, self.aid, d, _ts(d), "seated_leg_curl", 2, 50.0, 12, 1.0, False
                ),
            )
            sessions.append(WorkoutSessionObs(sid, self.aid, d, _ts(d), 60.0, sets, srpe=7.5))

        as_of = start + timedelta(days=35)
        anchor_cfg = AnchorSeriesConfig(
            exercise_code="barbell_back_squat",
            anchor_series_epoch=uuid4(),
            epoch_started_on=epoch_start,
        )
        state = evaluate_strength_domain_state(
            as_of_date=as_of,
            sessions=sessions,
            bodyweights=[DailyBodyweightObs(self.aid, start, _ts(start), 80.0)],
            cardio_sessions=[],
            anchor_configs=[anchor_cfg],
            planned_weekly_frequency=3,
            fallback_bodyweight_kg=80.0,
            catalog=self.catalog,
            config=self.cfg,
        )
        self.assertEqual(len(state.anchors), 1)
        anchor = state.anchors[0]
        # Only 3 sessions occurred on/after epoch_start (SC-14)
        self.assertEqual(anchor.sample_count, 3)
        self.assertIsNotNone(anchor.theil_sen_slope_pct_per_week)
        assert anchor.theil_sen_slope_pct_per_week is not None
        self.assertGreater(anchor.theil_sen_slope_pct_per_week, 1.0)

        # Accessory tracked separately
        self.assertEqual(len(state.accessories), 1)
        self.assertEqual(state.accessories[0].exercise_code, "seated_leg_curl")
        self.assertEqual(state.accessories[0].last_working_weight_kg, 50.0)

    def test_cardio_interference_and_session_volume_limit_flags(self) -> None:
        d = date(2026, 12, 15)
        sid = uuid4()
        # 12 working sets of squat -> exceeds 11-set session limit (BR-005)
        sets = tuple(
            WorkoutSetObs(uuid4(), sid, self.aid, d, _ts(d), "barbell_back_squat", i + 1, 100.0, 6, 2.0)
            for i in range(12)
        )
        session = WorkoutSessionObs(sid, self.aid, d, _ts(d), 75.0, sets, srpe=8.5)
        cardio = CardioSessionObs(
            uuid4(),
            self.aid,
            d,
            _ts(d),
            CardioModality.RUNNING,
            duration_min=40.0,
            srpe=7.0,
            hours_from_lower_body_strength=1.5,  # < 3.0 hours -> interference!
        )
        state = evaluate_strength_domain_state(
            as_of_date=d,
            sessions=[session],
            bodyweights=[],
            cardio_sessions=[cardio],
            anchor_configs=[],
            planned_weekly_frequency=3,
            fallback_bodyweight_kg=80.0,
            catalog=self.catalog,
            config=self.cfg,
        )
        self.assertTrue(any("session_volume_exceeded" in f for f in state.cardio_interference_flags))
        self.assertTrue(
            any("cardio_lower_interference:high" in f for f in state.cardio_interference_flags)
        )


if __name__ == "__main__":
    unittest.main()
