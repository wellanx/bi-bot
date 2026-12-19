"""Integration tests for profile, confirmations, JSON/CSV export, and hard delete (T-07.4).

Covers FR-001, FR-002, NFR-006.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.application.pipeline import AnalyticalPipelineOrchestrator, PipelineRequest
from engine.application.ports import FixedClock
from engine.application.services import (
    ConfirmationService,
    PrivacyPortabilityService,
    ProfileService,
)
from engine.domain.models.observations import (
    BiologicalSex,
    DailyBodyweightObs,
    NutritionGoal,
    NutritionMode,
    QCStatus,
    TrainingGoal,
)
from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import AEADCipher, KeyRing
from tests.markers import pytest


class TestApplicationServices(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)
        seed_catalog_and_versions_dbapi(self.conn)
        self.cipher = AEADCipher(KeyRing("v1", {"v1": b"\x44" * 32}))
        self.repo = SQLiteDataRepository(self.conn, self.cipher)
        self.now = datetime(2026, 5, 1, 10, 0, tzinfo=UTC)
        self.clock = FixedClock(self.now)
        self.profile_svc = ProfileService(self.repo, self.clock)
        self.confirm_svc = ConfirmationService(self.repo, self.clock)
        self.privacy_svc = PrivacyPortabilityService(self.repo)

    def tearDown(self) -> None:
        self.conn.close()

    @pytest.mark.req("FR-001", "FR-002", "NFR-006")
    def test_profile_registration_confirmations_export_and_hard_delete(self) -> None:
        aid = uuid4()
        prof = self.profile_svc.register_athlete(
            athlete_id=aid,
            timezone="Europe/Moscow",
            age_years=27,
            sex=BiologicalSex.MALE,
            height_cm=182.0,
            weight_kg=84.0,
            training_experience_months=18,
            training_goal=TrainingGoal.HYPERTROPHY,
            nutrition_goal=NutritionGoal.FAT_LOSS,
            nutrition_mode=NutritionMode.FULL,
            weekly_frequency=4,
        )
        loaded = self.profile_svc.get_current_profile(aid)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded.weight_kg, prof.weight_kg)

        # Save quarantined bodyweight and resolve it as rejected
        bw_id = self.repo.save_bodyweight(
            DailyBodyweightObs(aid, date(2026, 5, 1), self.now, 140.0, QCStatus.QUARANTINED_OUTLIER)
        )
        self.assertTrue(
            self.confirm_svc.resolve_quarantined_observation(
                aid, "daily_bodyweight", bw_id, confirm_as_real=False
            )
        )
        row_qc = self.conn.execute(
            "SELECT qc_status FROM daily_bodyweight WHERE bw_id = ?", (str(bw_id),)
        ).fetchone()[0]
        self.assertEqual(row_qc, "rejected")

        # Run pipeline to produce a recommendation and accept it
        orch = AnalyticalPipelineOrchestrator(self.repo, self.clock)
        res = orch.run(PipelineRequest(aid, date(2026, 5, 1), self.now))
        self.assertGreaterEqual(len(res.proposals), 1)
        prop_id = res.proposals[0].proposal_id
        outcome = self.confirm_svc.decide_proposal(aid, prop_id, accept=True)
        self.assertTrue(outcome.updated)
        self.assertEqual(outcome.new_status, "accepted")

        # JSON & CSV export
        json_text = self.privacy_svc.export_json(aid)
        parsed = json.loads(json_text)
        self.assertEqual(parsed["athlete_id"], str(aid))
        self.assertEqual(len(parsed["daily_bodyweight"]), 1)

        csv_files = self.privacy_svc.export_csv_tables(aid)
        self.assertIn("daily_bodyweight.csv", csv_files)
        self.assertIn("140.0", csv_files["daily_bodyweight.csv"])

        # Hard delete
        self.assertTrue(self.privacy_svc.hard_delete(aid))
        self.assertIsNone(self.profile_svc.get_current_profile(aid))


if __name__ == "__main__":
    unittest.main()
