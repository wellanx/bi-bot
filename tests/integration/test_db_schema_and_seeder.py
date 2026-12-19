"""Integration tests for 3-layer DB schema, CHECK constraints, ORM parity, and seeder (T-07.1).

Covers ADR-002, ADR-004, ADR-005, BR-002, BR-005, NFR-008.
"""

from __future__ import annotations

import ast
import sqlite3
import unittest
from pathlib import Path

from engine.infrastructure.db.schema_sql import ALL_TABLE_NAMES, apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from tests.markers import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestDatabaseSchemaAndSeeder(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    @pytest.mark.req("ADR-002", "ADR-004")
    def test_all_22_tables_created_and_match_orm_models_ast(self) -> None:
        rows = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
        ).fetchall()
        created = {r[0] for r in rows}
        self.assertEqual(created, set(ALL_TABLE_NAMES))

        # Verify SQLAlchemy ORM models.py is valid Python AST and defines every table
        models_path = REPO_ROOT / "src" / "engine" / "infrastructure" / "db" / "models.py"
        tree = ast.parse(models_path.read_text(encoding="utf-8"))
        orm_tables: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "__tablename__":
                        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                            orm_tables.add(node.value.value)
        self.assertEqual(orm_tables, set(ALL_TABLE_NAMES))

        # Verify Alembic migration parses cleanly
        mig_path = REPO_ROOT / "alembic" / "versions" / "0001_initial_schema.py"
        ast.parse(mig_path.read_text(encoding="utf-8"))

    @pytest.mark.req("BR-002")
    def test_forbidden_metrics_physically_absent_from_schema(self) -> None:
        cardio_cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(cardio_sessions);").fetchall()
        }
        self.assertNotIn("calories", cardio_cols)
        self.assertNotIn("calories_kcal", cardio_cols)
        self.assertNotIn("active_calories", cardio_cols)

        wearable_cols = {
            r[1] for r in self.conn.execute("PRAGMA table_info(wearable_daily_metrics);").fetchall()
        }
        forbidden_wearable = {
            "calories",
            "calories_kcal",
            "readiness_score",
            "rem_sleep_min",
            "deep_sleep_min",
            "body_fat_pct",
        }
        self.assertTrue(wearable_cols.isdisjoint(forbidden_wearable))

    @pytest.mark.req("ADR-005", "BR-005", "NFR-008")
    def test_check_constraints_enforced_at_db_level(self) -> None:
        seed_catalog_and_versions_dbapi(self.conn)

        # 1. weight_alpha must be in (0.5, 1.0)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO exercise_muscle_weights (exercise_code, muscle_group, weight_alpha) "
                "VALUES ('barbell_bench_press', 'forearms', 0.75)"
            )

        # Create athlete + calculation run for downstream checks
        self.conn.execute(
            "INSERT INTO athletes (athlete_id, timezone, created_at) "
            "VALUES ('a1', 'UTC', '2026-01-01T00:00:00+00:00')"
        )
        self.conn.execute(
            "INSERT INTO calculation_runs (run_id, athlete_id, as_of_date, input_cutoff_ts, "
            "algo_version_set_json, is_replay, created_at) "
            "VALUES ('r1', 'a1', '2026-05-01', '2026-05-01T23:59:59+00:00', '{}', 0, '2026-05-01T23:59:59+00:00')"
        )

        # 2. Subjective recovery scales must stay in 1..5 and joint_pain in 0..10
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO daily_recovery_subjective (recovery_id, athlete_id, obs_date, recorded_at, sleep_quality) "
                "VALUES ('rec1', 'a1', '2026-05-01', '2026-05-01T08:00:00+00:00', 6)"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO daily_recovery_subjective (recovery_id, athlete_id, obs_date, recorded_at, joint_pain) "
                "VALUES ('rec2', 'a1', '2026-05-01', '2026-05-01T08:00:00+00:00', 11)"
            )

        # 3. recommendations_audit MUST reject causal_lint_passed = 0 (NFR-008)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO recommendations_audit ("
                "proposal_id, run_id, athlete_id, as_of_date, rule_id, action_code, parameters_json, "
                "confidence, what_changed, why_signals, next_review_condition, causal_lint_passed"
                ") VALUES ('p1', 'r1', 'a1', '2026-05-01', 'D3', 'INCREASE', '{}', 'high', 'w', 'y', 'n', 0)"
            )

    @pytest.mark.req("ADR-002", "BR-005", "ADR-003")
    def test_seeder_is_idempotent_and_populates_21_exercises_and_v1_0_0(self) -> None:
        r1 = seed_catalog_and_versions_dbapi(self.conn)
        r2 = seed_catalog_and_versions_dbapi(self.conn)
        self.assertEqual(r1, r2)
        self.assertEqual(r1.exercises_upserted, 21)
        self.assertGreater(r1.muscle_weights_upserted, 21)

        ex_count = self.conn.execute("SELECT COUNT(*) FROM exercises").fetchone()[0]
        ver_count = self.conn.execute("SELECT COUNT(*) FROM algorithm_versions WHERE semver='1.0.0'").fetchone()[0]
        self.assertEqual(ex_count, 21)
        self.assertEqual(ver_count, 1)


if __name__ == "__main__":
    unittest.main()
