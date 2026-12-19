"""Unit tests for M6 multidimensional recovery monitor MAA (T-04.3)."""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from engine.domain.config import build_default_v1_0_0
from engine.domain.models.observations import DailyRecoverySubjectiveObs
from engine.domain.models.state import ChannelZone
from engine.domain.services.recovery_monitor import evaluate_recovery_domain_state
from tests.markers import pytest


def _ts(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 8, 0, tzinfo=UTC)


@pytest.mark.req("FR-013", "BR-002", "NFR-004")
class TestRecoveryMonitorM6(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.aid = uuid4()

    def test_independent_channels_and_multi_day_red_streak_sc17(self) -> None:
        start = date(2026, 11, 1)
        obs: list[DailyRecoverySubjectiveObs] = []
        # 28 days baseline: sleep 7.8h, quality 4, fatigue 2, stress 2, pain 0
        for day in range(28):
            d = start + timedelta(days=day)
            obs.append(
                DailyRecoverySubjectiveObs(
                    self.aid, d, _ts(d),
                    sleep_hours=7.8,
                    sleep_quality=4,
                    fatigue=2,
                    stress=2,
                    joint_pain=0,
                    doms=2,
                )
            )
        # Next 6 days: fatigue=5, stress=5 -> 2 red subjective channels for >= 5 days (SC-17)
        for day in range(28, 34):
            d = start + timedelta(days=day)
            obs.append(
                DailyRecoverySubjectiveObs(
                    self.aid, d, _ts(d),
                    sleep_hours=7.6,
                    sleep_quality=4,
                    fatigue=5,
                    stress=5,
                    joint_pain=0,
                    doms=2,
                )
            )

        as_of = start + timedelta(days=33)
        state = evaluate_recovery_domain_state(as_of, obs, self.cfg)
        by_name = {c.channel_name: c for c in state.channels}

        self.assertEqual(by_name["fatigue"].zone, ChannelZone.RED)
        self.assertGreaterEqual(by_name["fatigue"].consecutive_days_in_zone, 5)
        self.assertEqual(by_name["stress"].zone, ChannelZone.RED)
        self.assertGreaterEqual(by_name["stress"].consecutive_days_in_zone, 5)
        # Sleep remains independently GREEN (no composite score blending!)
        self.assertEqual(by_name["sleep_hours"].zone, ChannelZone.GREEN)

    def test_subjective_sleep_quality_1_overrides_good_duration_sc19_and_sc23_and_sc22(self) -> None:
        d1 = date(2026, 12, 17)
        d2 = date(2026, 12, 18)
        obs = [
            DailyRecoverySubjectiveObs(
                self.aid, d1, _ts(d1),
                sleep_hours=7.5,
                sleep_quality=1,  # SC-19: poor subjective sleep despite 7.5h TST
                joint_pain=6,  # SC-22: alert #1
            ),
            DailyRecoverySubjectiveObs(
                self.aid, d2, _ts(d2),
                sleep_hours=5.5,  # SC-23: <= 6.0h acute sleep deprivation
                sleep_quality=1,
                joint_pain=6,  # SC-22: alert #2
            ),
        ]
        state = evaluate_recovery_domain_state(d2, obs, self.cfg)
        by_name = {c.channel_name: c for c in state.channels}

        self.assertEqual(by_name["sleep_quality"].zone, ChannelZone.RED)
        self.assertEqual(by_name["joint_pain"].zone, ChannelZone.RED)
        self.assertTrue(state.acute_sleep_deprivation_flag)
        self.assertEqual(state.joint_pain_alert_count_7d, 2)


if __name__ == "__main__":
    unittest.main()
