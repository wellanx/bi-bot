"""Integration tests for 8-stage Pipeline Orchestrator and deterministic Replay (T-07.3).

Covers NFR-001, ADR-004, TR-02, BR-001, NFR-008.
"""

from __future__ import annotations

import sqlite3
import unittest
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from engine.application.pipeline import AnalyticalPipelineOrchestrator, PipelineRequest
from engine.application.ports import FixedClock
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    DailyBodyweightObs,
    DailyNutritionObs,
    DailyRecoverySubjectiveObs,
    NutritionGoal,
    NutritionMode,
    REDsScreeningObs,
    TrainingGoal,
    WorkoutSessionObs,
    WorkoutSetObs,
)
from engine.domain.models.state import DecisionRuleID, NutritionOperationalMode
from engine.domain.services.strength_state import AnchorSeriesConfig
from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import AEADCipher, KeyRing
from tests.markers import pytest


class TestPipelineOrchestratorAndReplay(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)
        seed_catalog_and_versions_dbapi(self.conn)
        cipher = AEADCipher(KeyRing("v1", {"v1": b"\x33" * 32}))
        self.repo = SQLiteDataRepository(self.conn, cipher)

    def tearDown(self) -> None:
        self.conn.close()

    def _seed_21_days(self, athlete_id, start: date) -> AnchorSeriesConfig:
        t0 = datetime(start.year, start.month, start.day, 8, 0, tzinfo=UTC)
        self.repo.create_athlete(athlete_id, "UTC", t0)
        profile = AthleteProfile(
            athlete_id=athlete_id,
            age_years=29,
            sex=BiologicalSex.MALE,
            height_cm=180.0,
            weight_kg=82.0,
            training_experience_months=30,
            training_goal=TrainingGoal.POWERBUILDING,
            nutrition_goal=NutritionGoal.FAT_LOSS,
            nutrition_mode=NutritionMode.FULL,
            weekly_frequency=3,
            recorded_at=t0,
        )
        self.repo.save_profile(profile, start)

        for i in range(21):
            d = start + timedelta(days=i)
            ts = datetime(d.year, d.month, d.day, 9, 0, tzinfo=UTC)
            self.repo.save_bodyweight(DailyBodyweightObs(athlete_id, d, ts, 82.0 - 0.05 * i))
            self.repo.save_nutrition(
                DailyNutritionObs(athlete_id, d, ts, NutritionMode.FULL, 2200.0, 170.0, 65.0, 233.0)
            )
            self.repo.save_recovery(
                DailyRecoverySubjectiveObs(
                    athlete_id, d, ts, sleep_hours=7.5, sleep_quality=4, fatigue=4, soreness=4, stress=4, mood=4, joint_pain=0
                )
            )
            if i % 3 == 0:
                sid = uuid4()
                self.repo.save_workout_session(
                    WorkoutSessionObs(
                        sid,
                        athlete_id,
                        d,
                        ts,
                        60.0,
                        (
                            WorkoutSetObs(
                                uuid4(), sid, athlete_id, d, ts, "barbell_bench_press", 1, 100.0 + 0.25 * i, 5, 1.5, True
                            ),
                        ),
                        session_rpe=7.5,
                    )
                )
        return AnchorSeriesConfig("barbell_bench_press", uuid4(), epoch_started_on=start)

    @pytest.mark.req("NFR-001", "ADR-004", "TR-02", "NFR-008")
    def test_pipeline_end_to_end_and_deterministic_replay_with_future_t_plus_1_data(self) -> None:
        aid = uuid4()
        start = date(2026, 4, 1)
        anchor = self._seed_21_days(aid, start)

        as_of_t = start + timedelta(days=20)
        cutoff_t = datetime(as_of_t.year, as_of_t.month, as_of_t.day, 23, 59, tzinfo=UTC)
        clock = FixedClock(cutoff_t)
        orch = AnalyticalPipelineOrchestrator(self.repo, clock)

        res_prod = orch.run(
            PipelineRequest(
                athlete_id=aid,
                as_of_date=as_of_t,
                input_cutoff_ts=cutoff_t,
                is_replay=False,
                anchor_configs=(anchor,),
                current_calorie_target_kcal=2200.0,
                current_protein_target_g=170.0,
                current_fat_target_g=65.0,
            )
        )
        self.assertFalse(res_prod.is_replay)
        self.assertGreater(len(res_prod.strength_state.anchors), 0)
        self.assertEqual(res_prod.strength_state.anchors[0].sample_count, 7)

        # Inject future T+1 data (must NOT affect Replay of day T!)
        t_plus_1 = as_of_t + timedelta(days=1)
        ts_plus_1 = datetime(t_plus_1.year, t_plus_1.month, t_plus_1.day, 8, 0, tzinfo=UTC)
        self.repo.save_bodyweight(DailyBodyweightObs(aid, t_plus_1, ts_plus_1, 75.0))
        self.repo.save_nutrition(
            DailyNutritionObs(aid, t_plus_1, ts_plus_1, NutritionMode.FULL, 4500.0, 200.0, 120.0, 600.0)
        )

        # Run Replay for day T after T+1 data exists
        res_replay = orch.run_replay(
            athlete_id=aid,
            as_of_date=as_of_t,
            input_cutoff_ts=cutoff_t,
            anchor_configs=(anchor,),
            current_calorie_target_kcal=2200.0,
            current_protein_target_g=170.0,
            current_fat_target_g=65.0,
        )
        self.assertTrue(res_replay.is_replay)
        self.assertNotEqual(res_replay.run_id, res_prod.run_id)
        self.assertEqual(res_replay.digest_sha256, res_prod.digest_sha256)

        # Verify DB contains both 1 prod run (is_replay=0) and 1 replay run (is_replay=1)
        runs = self.conn.execute(
            "SELECT is_replay FROM calculation_runs WHERE athlete_id = ? ORDER BY is_replay",
            (str(aid),),
        ).fetchall()
        self.assertEqual([r[0] for r in runs], [0, 1])

    @pytest.mark.req("BR-001", "NFR-008")
    def test_pipeline_enforces_d9_reds_veto_and_persists_causal_lint_passed(self) -> None:
        aid = uuid4()
        start = date(2026, 4, 1)
        anchor = self._seed_21_days(aid, start)
        as_of_t = start + timedelta(days=20)
        cutoff_t = datetime(as_of_t.year, as_of_t.month, as_of_t.day, 23, 59, tzinfo=UTC)

        # Save REDs screening with 2 positive flags
        self.repo.save_reds_screening(
            REDsScreeningObs(uuid4(), aid, as_of_t, cutoff_t - timedelta(hours=1), positive_flags_count=2),
            {"flag1": True, "flag2": True},
        )

        orch = AnalyticalPipelineOrchestrator(self.repo, FixedClock(cutoff_t))
        res = orch.run(
            PipelineRequest(
                athlete_id=aid,
                as_of_date=as_of_t,
                input_cutoff_ts=cutoff_t,
                anchor_configs=(anchor,),
                current_calorie_target_kcal=2000.0,
                current_protein_target_g=165.0,
                current_fat_target_g=60.0,
            )
        )
        self.assertEqual(
            res.operational_modes.nutrition_mode,
            NutritionOperationalMode.REDS_PAUSE_STABILIZATION,
        )
        self.assertTrue(any(p.rule_id == DecisionRuleID.D9 for p in res.proposals))
        recs = self.repo.list_recommendations(aid, as_of_t)
        self.assertGreaterEqual(len(recs), 1)
        self.assertTrue(all(r["causal_lint_passed"] == 1 for r in recs))


if __name__ == "__main__":
    unittest.main()
