"""Integration tests for deferred decision verification (T-07.5, FR-017, AC-005)."""

from __future__ import annotations

import json
import sqlite3
import unittest
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from engine.application.verification import DecisionVerificationService
from engine.domain.models.observations import DailyBodyweightObs
from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import AEADCipher, KeyRing
from tests.markers import pytest


class TestDecisionVerification(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)
        seed_catalog_and_versions_dbapi(self.conn)
        self.repo = SQLiteDataRepository(self.conn, AEADCipher(KeyRing("v1", {"v1": b"\x55" * 32})))
        self.svc = DecisionVerificationService(self.repo)

    def tearDown(self) -> None:
        self.conn.close()

    @pytest.mark.req("FR-017", "AC-005")
    def test_d8_verification_matches_weight_drop_and_is_idempotent(self) -> None:
        aid = uuid4()
        start = date(2026, 4, 1)
        ts0 = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)
        self.repo.create_athlete(aid, "UTC", ts0)

        # Insert calculation_run + accepted D8 proposal on day 10 (reduce calories -150 kcal)
        prop_date = start + timedelta(days=10)
        run_id = str(uuid4())
        prop_id = str(uuid4())
        self.conn.execute(
            "INSERT INTO calculation_runs (run_id, athlete_id, as_of_date, input_cutoff_ts, "
            "algo_version_set_json, is_replay, created_at) VALUES (?, ?, ?, ?, '{}', 0, ?)",
            (run_id, str(aid), prop_date.isoformat(), ts0.isoformat(), ts0.isoformat()),
        )
        self.conn.execute(
            "INSERT INTO recommendations_audit ("
            "proposal_id, run_id, athlete_id, as_of_date, rule_id, action_code, parameters_json, "
            "confidence, what_changed, why_signals, next_review_condition, causal_lint_passed, "
            "requires_user_confirmation, user_status) "
            "VALUES (?, ?, ?, ?, 'D8', 'ADJUST_CALORIES', ?, 'high', 'w', 'y', 'n', 1, 1, 'accepted')",
            (prop_id, run_id, str(aid), prop_date.isoformat(), json.dumps({"delta_kcal": -150.0})),
        )
        self.conn.commit()

        # Pre-decision weights ~80.0 kg; post-decision weights (day 18..24) ~79.1 kg
        for offset in range(-4, 1):
            d = prop_date + timedelta(days=offset)
            self.repo.save_bodyweight(
                DailyBodyweightObs(aid, d, datetime(d.year, d.month, d.day, 8, tzinfo=UTC), 80.0)
            )
        for offset in range(10, 15):
            d = prop_date + timedelta(days=offset)
            self.repo.save_bodyweight(
                DailyBodyweightObs(aid, d, datetime(d.year, d.month, d.day, 8, tzinfo=UTC), 79.1)
            )

        # Before 14 days elapse -> nothing verified yet
        early = self.svc.verify_due_decisions(
            aid, prop_date + timedelta(days=10), datetime(2026, 4, 21, 23, 59, tzinfo=UTC)
        )
        self.assertEqual(early, [])

        # At day +14 -> matched!
        verify_date = prop_date + timedelta(days=14)
        cutoff = datetime(verify_date.year, verify_date.month, verify_date.day, 23, 59, tzinfo=UTC)
        res1 = self.svc.verify_due_decisions(aid, verify_date, cutoff)
        self.assertEqual(len(res1), 1)
        self.assertEqual(res1[0].outcome_status, "matched")
        self.assertAlmostEqual(float(res1[0].observed_outcome["delta_kg"]), -0.9, places=2)  # type: ignore[arg-type]

        # Re-running is idempotent (no duplicate verifications)
        res2 = self.svc.verify_due_decisions(aid, verify_date, cutoff)
        self.assertEqual(res2, [])


if __name__ == "__main__":
    unittest.main()
