"""Integration tests for REST API, Telegram WebApp auth -> JWT, and security (T-08.1, T-08.2).

Covers FR-017, NFR-006, TR-05, AQ-004, DEC-09.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID, uuid4

from engine.application.ports import FixedClock
from engine.domain.models.observations import (
    DailyBodyweightObs,
    DailyNutritionObs,
    DailyRecoverySubjectiveObs,
    NutritionMode,
    QCStatus,
)
from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import AEADCipher, KeyRing
from engine.infrastructure.security.secrets import MissingSecretError, load_runtime_secrets, load_secret
from engine.interfaces.api.auth import verify_jwt
from engine.interfaces.api.service import ApiConfig, ApiError, ApiFacade
from tests.markers import pytest


def _build_signed_init_data(
    bot_token: str,
    user_id: int,
    auth_ts: int,
    *,
    tamper_hash: bool = False,
) -> str:
    data = {
        "auth_date": str(auth_ts),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps({"id": user_id, "language_code": "ru"}, separators=(",", ":")),
    }
    check_str = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    digest = hmac.new(secret_key, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
    if tamper_hash:
        digest = "0" * 64
    data["hash"] = digest
    return urlencode(data)


class TestApiAndSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)
        seed_catalog_and_versions_dbapi(self.conn)
        self.cipher = AEADCipher(KeyRing("v1", {"v1": b"\x77" * 32}))
        self.repo = SQLiteDataRepository(self.conn, self.cipher)
        self.now = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
        self.clock = FixedClock(self.now)
        self.api_cfg = ApiConfig(
            bot_token="123456789:TEST_BOT_TOKEN_FOR_UNIT_TESTS_ONLY",
            jwt_secret="unit-test-jwt-secret-key-at-least-32-bytes",
            webhook_secret="unit-test-webhook-secret-token",
        )
        self.facade = ApiFacade(self.repo, self.clock, self.api_cfg)

    def tearDown(self) -> None:
        self.conn.close()

    @pytest.mark.req("NFR-006", "AQ-004")
    def test_telegram_init_data_auth_and_jwt_isolation(self) -> None:
        init_data = _build_signed_init_data(
            self.api_cfg.bot_token, user_id=777001, auth_ts=int(self.now.timestamp()) - 60
        )
        auth_res = self.facade.authenticate_telegram_webapp(init_data)
        self.assertEqual(auth_res["token_type"], "bearer")
        self.assertFalse(auth_res["has_profile"])

        claims = verify_jwt(auth_res["access_token"], self.api_cfg.jwt_secret, now_utc=self.now)
        resolved = self.facade.require_athlete_id(f"Bearer {auth_res['access_token']}")
        self.assertEqual(claims.athlete_id, resolved)

        # Re-authenticating the same Telegram user returns the same athlete_id
        auth_res_2 = self.facade.authenticate_telegram_webapp(init_data)
        resolved_2 = self.facade.require_athlete_id(f"Bearer {auth_res_2['access_token']}")
        self.assertEqual(resolved, resolved_2)

        # Tampered initData is rejected with 401
        bad_init = _build_signed_init_data(
            self.api_cfg.bot_token,
            user_id=777001,
            auth_ts=int(self.now.timestamp()) - 60,
            tamper_hash=True,
        )
        with self.assertRaises(ApiError) as ctx:
            self.facade.authenticate_telegram_webapp(bad_init)
        self.assertEqual(ctx.exception.status_code, 401)

        # Webhook secret check
        self.assertTrue(self.facade.verify_telegram_webhook(self.api_cfg.webhook_secret))
        with self.assertRaises(ApiError) as ctx_w:
            self.facade.verify_telegram_webhook("wrong-token")
        self.assertEqual(ctx_w.exception.status_code, 403)

    @pytest.mark.req("FR-017", "NFR-006")
    def test_full_api_lifecycle_dashboard_export_and_hard_delete(self) -> None:
        init_data = _build_signed_init_data(
            self.api_cfg.bot_token, user_id=888002, auth_ts=int(self.now.timestamp()) - 30
        )
        token = self.facade.authenticate_telegram_webapp(init_data)["access_token"]
        athlete_id = self.facade.require_athlete_id(f"Bearer {token}")

        # 1. Create profile
        prof_res = self.facade.upsert_profile(
            athlete_id,
            {
                "timezone": "Europe/Moscow",
                "age_years": 30,
                "sex": "male",
                "height_cm": 180,
                "weight_kg": 81.4,
                "training_experience_months": 24,
                "training_goal": "hypertrophy",
                "nutrition_goal": "fat_loss",
                "nutrition_mode": "full",
                "weekly_frequency": 4,
            },
        )
        self.assertEqual(prof_res["status"], "saved")

        # 2. Log workout set + repeat last session
        set_res = self.facade.log_workout_set(
            athlete_id,
            {"exercise": "жим штанги лёжа", "weight_kg": 97.5, "reps": 5, "rir": 2, "sets_count": 2},
        )
        self.assertTrue(set_res["e1rm"]["in_range"])
        self.assertGreater(set_res["e1rm"]["mean_kg"], 110.0)
        self.assertGreater(set_res["e1rm"]["sigma_kg"], 0.0)

        rep_res = self.facade.repeat_last_workout(athlete_id)
        self.assertEqual(rep_res["sets_copied"], 2)

        # 3. Log bodyweight + full nutrition (separate fat & carbs)
        nutr_res = self.facade.log_nutrition_and_weight(
            athlete_id,
            {"weight_kg": 81.3, "calories_kcal": 2240, "protein_g": 172, "fat_g": 62, "carbs_g": 248},
        )
        self.assertEqual(nutr_res["fat_g"], 62)
        self.assertEqual(nutr_res["carbs_g"], 248)

        # 4. Log recovery check-in (stress 1-5 & joint pain 0-10)
        chk_res = self.facade.log_recovery_checkin(
            athlete_id,
            {"sleep_hours": 7.1, "sleep_quality": 4, "fatigue": 4, "stress": 4, "joint_pain": 1},
        )
        self.assertEqual(chk_res["stress"], 4)
        self.assertEqual(chk_res["joint_pain"], 1)

        # 5. Dashboard payload obeys DEC-09 (no internal machine codes or rule codes)
        dash = self.facade.get_dashboard(athlete_id)
        self.assertTrue(dash["has_profile"])
        dash_text = json.dumps(dash, ensure_ascii=False)
        for forbidden in ("active_adaptive", "reds_pause_stabilization", "quarantined_outlier", "CUSUM", "PELT"):
            self.assertNotIn(forbidden, dash_text)
        self.assertNotIn("высокая точность", dash_text)

        # Russian muscle labels, anchor points history, last_by_exercise, and set deletion
        muscles = [row["muscle"] for row in dash["workout"]["weekly_volume"]]
        self.assertIn("грудные", muscles)
        self.assertNotIn("pectorals", muscles)
        self.assertIn("barbell_bench_press", dash["workout"]["last_by_exercise"])
        self.assertEqual(dash["workout"]["last_by_exercise"]["barbell_bench_press"]["weight_kg"], 97.5)

        # Log a second anchor exercise and verify both appear with points history
        self.facade.log_workout_set(
            athlete_id,
            {"exercise": "barbell_back_squat", "weight_kg": 120.0, "reps": 5, "rir": 2, "sets_count": 1},
        )
        dash2 = self.facade.get_dashboard(athlete_id)
        anchor_codes = [a["exercise_code"] for a in dash2["workout"]["anchors"]]
        self.assertIn("barbell_bench_press", anchor_codes)
        self.assertIn("barbell_back_squat", anchor_codes)
        for a in dash2["workout"]["anchors"]:
            self.assertTrue(len(a["points"]) >= 1)
        squat_set_id = next(
            row["set_id"] for row in dash2["workout"]["today_sets"] if row["exercise_code"] == "barbell_back_squat"
        )
        del_set_res = self.facade.delete_workout_set(athlete_id, UUID(squat_set_id))
        self.assertTrue(del_set_res["deleted"])

        # 6. Export JSON & CSV, then cascading hard delete
        exported_json = json.loads(self.facade.export_json(athlete_id))
        self.assertEqual(exported_json["athlete_id"], str(athlete_id))
        self.assertGreaterEqual(len(exported_json["workout_sets"]), 4)

        csv_tables = self.facade.export_csv_tables(athlete_id)
        self.assertIn("daily_nutrition.csv", csv_tables)
        self.assertIn("2240", csv_tables["daily_nutrition.csv"])

        del_res = self.facade.hard_delete_account(athlete_id)
        self.assertTrue(del_res["deleted"])
        self.assertIsNone(self.repo.get_athlete_timezone(athlete_id))

    @pytest.mark.req("NFR-006", "TR-05")
    def test_docker_secrets_loader_and_redacted_repr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sec_dir = Path(tmp)
            for name, val in {
                "bot_token": "secret-bot-token-value",
                "jwt_secret": "secret-jwt-value",
                "aead_key": "secret-aead-value",
                "webhook_secret": "secret-webhook-value",
            }.items():
                (sec_dir / name).write_text(val + "\n", encoding="utf-8")

            loaded = load_runtime_secrets(secrets_dir=sec_dir)
            self.assertEqual(loaded.bot_token, "secret-bot-token-value")
            self.assertNotIn("secret-bot-token-value", repr(loaded))

            with self.assertRaises(MissingSecretError):
                load_secret("nonexistent_secret_xyz", "NONEXISTENT_ENV_XYZ", secrets_dir=sec_dir)

    @pytest.mark.req("FR-002", "FR-015")
    def test_quarantined_outlier_resolution_and_safety_restriction_flag(self) -> None:
        init_data = _build_signed_init_data(
            self.api_cfg.bot_token, user_id=999003, auth_ts=int(self.now.timestamp()) - 10
        )
        token = self.facade.authenticate_telegram_webapp(init_data)["access_token"]
        athlete_id = self.facade.require_athlete_id(f"Bearer {token}")

        self.facade.upsert_profile(
            athlete_id,
            {
                "timezone": "UTC",
                "age_years": 25,
                "sex": "female",
                "height_cm": 168,
                "weight_kg": 58.0,
                "training_experience_months": 18,
                "training_goal": "hypertrophy",
                "nutrition_goal": "fat_loss",
                "nutrition_mode": "full",
                "weekly_frequency": 4,
            },
        )

        # Insert a quarantined bodyweight outlier and resolve it
        bw_id = self.repo.save_bodyweight(
            DailyBodyweightObs(
                athlete_id=athlete_id,
                obs_date=self.now.date(),
                recorded_at=self.now,
                weight_kg=91.2,
                qc_status=QCStatus.QUARANTINED_OUTLIER,
            )
        )
        res = self.facade.resolve_outlier(athlete_id, "daily_bodyweight", bw_id, confirm_as_real=False)
        self.assertTrue(res["updated"])

        # Log acute joint pain 6/10 -> safety_restricted becomes True in dashboard
        self.facade.log_recovery_checkin(
            athlete_id,
            {"sleep_hours": 7.0, "sleep_quality": 4, "fatigue": 4, "stress": 4, "joint_pain": 6},
        )
        dash = self.facade.get_dashboard(athlete_id)
        self.assertTrue(dash["safety_restricted"])

    def test_checkin_reminder_schedule_and_deduplication(self) -> None:
        init_data = _build_signed_init_data(
            self.api_cfg.bot_token, user_id=555004, auth_ts=int(self.now.timestamp()) - 10
        )
        token = self.facade.authenticate_telegram_webapp(init_data)["access_token"]
        athlete_id = self.facade.require_athlete_id(f"Bearer {token}")

        res = self.facade.update_checkin_reminder(
            athlete_id,
            {"enabled": True, "reminder_time": "09:15", "timezone": "Europe/Moscow"},
        )
        self.assertTrue(res["enabled"])
        self.assertEqual(res["reminder_time"], "09:15")
        self.assertEqual(res["timezone"], "Europe/Moscow")

        # 06:10 UTC = 09:10 MSK -> not due yet
        self.assertEqual(
            self.repo.list_due_checkin_reminders(datetime(2026, 12, 20, 6, 10, tzinfo=UTC)),
            [],
        )
        # 06:20 UTC = 09:20 MSK -> due!
        due = self.repo.list_due_checkin_reminders(datetime(2026, 12, 20, 6, 20, tzinfo=UTC))
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["telegram_chat_id"], 555004)

        # Mark as sent -> no longer due on the same day
        self.repo.mark_checkin_reminder_sent(
            athlete_id, due[0]["local_date"], datetime(2026, 12, 20, 6, 20, tzinfo=UTC)
        )
        self.assertEqual(
            self.repo.list_due_checkin_reminders(datetime(2026, 12, 20, 6, 25, tzinfo=UTC)),
            [],
        )


if __name__ == "__main__":
    unittest.main()
