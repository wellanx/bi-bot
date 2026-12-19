"""Integration tests for timezone-aware scheduler and advisory lock coordination (T-07.6).

Covers ADR-002 (no Redis/Celery; advisory lock) and TR-04 (athlete timezone local obs_date).
"""

from __future__ import annotations

import sqlite3
import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.application.pipeline import AnalyticalPipelineOrchestrator
from engine.application.ports import FixedClock
from engine.application.services import ProfileService
from engine.application.verification import DecisionVerificationService
from engine.domain.models.observations import (
    BiologicalSex,
    NutritionGoal,
    NutritionMode,
    TrainingGoal,
)
from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.scheduler.worker import (
    InMemoryAdvisoryLock,
    TimezoneAwareScheduler,
    derive_lock_key,
)
from engine.infrastructure.security.aead import AEADCipher, KeyRing
from tests.markers import pytest


class TestTimezoneAwareScheduler(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)
        seed_catalog_and_versions_dbapi(self.conn)
        self.repo = SQLiteDataRepository(self.conn, AEADCipher(KeyRing("v1", {"v1": b"\x66" * 32})))

    def tearDown(self) -> None:
        self.conn.close()

    @pytest.mark.req("ADR-002", "TR-04")
    def test_scheduler_respects_athlete_timezone_and_advisory_lock(self) -> None:
        # 19:00 UTC -> 22:00 in Europe/Moscow (UTC+3), 15:00 in America/New_York (EDT UTC-4)
        now_utc = datetime(2026, 5, 1, 19, 0, tzinfo=UTC)
        clock = FixedClock(now_utc)
        prof_svc = ProfileService(self.repo, clock)

        a_msk = uuid4()
        a_nyc = uuid4()
        for aid, tz in ((a_msk, "Europe/Moscow"), (a_nyc, "America/New_York")):
            prof_svc.register_athlete(
                athlete_id=aid,
                timezone=tz,
                age_years=30,
                sex=BiologicalSex.MALE,
                height_cm=180.0,
                weight_kg=80.0,
                training_experience_months=12,
                training_goal=TrainingGoal.HYPERTROPHY,
                nutrition_goal=NutritionGoal.MAINTENANCE_RECOMP,
                nutrition_mode=NutritionMode.BASIC,
                weekly_frequency=3,
            )

        lock = InMemoryAdvisoryLock()
        orch = AnalyticalPipelineOrchestrator(self.repo, clock)
        verifier = DecisionVerificationService(self.repo)
        scheduler = TimezoneAwareScheduler(
            repo=self.repo,
            clock=clock,
            lock=lock,
            orchestrator=orch,
            verifier=verifier,
            target_local_hour=22,
        )

        # First tick: only Moscow athlete (22:00 local) runs; NYC (15:00 local) is skipped
        rep1 = scheduler.tick()
        self.assertEqual(rep1.executed_athlete_ids, (a_msk,))
        self.assertEqual(rep1.skipped_timezone_count, 1)
        self.assertEqual(rep1.skipped_locked_count, 0)

        # Hold advisory lock externally -> Moscow athlete must be skipped_locked
        lk = derive_lock_key("daily_pipeline", a_msk, date(2026, 5, 1))
        self.assertTrue(lock.try_acquire(lk))
        rep2 = scheduler.tick()
        self.assertEqual(rep2.executed_athlete_ids, ())
        self.assertEqual(rep2.skipped_locked_count, 1)
        lock.release(lk)


if __name__ == "__main__":
    unittest.main()
