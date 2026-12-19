"""Integration tests for AEAD encryption, athlete_id isolation, and zero lookahead (T-07.2).

Covers NFR-006, TR-02, TR-05, ADR-004.
"""

from __future__ import annotations

import sqlite3
import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    DailyBodyweightObs,
    DailyNutritionObs,
    NutritionGoal,
    NutritionMode,
    REDsScreeningObs,
    TrainingGoal,
)
from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import (
    AEADCipher,
    DecryptionError,
    KeyRing,
    hash_telegram_user_id,
)
from tests.markers import pytest


def _make_cipher() -> AEADCipher:
    kr = KeyRing(
        active_version="v1",
        keys={
            "v1": b"\x11" * 32,
            "v2": b"\x22" * 32,
        },
    )
    return AEADCipher(kr)


class TestAEADAndRepositories(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)
        seed_catalog_and_versions_dbapi(self.conn)
        self.cipher = _make_cipher()
        self.repo = SQLiteDataRepository(self.conn, self.cipher)

    def tearDown(self) -> None:
        self.conn.close()

    @pytest.mark.req("NFR-006", "TR-05")
    def test_aead_roundtrip_tamper_detection_and_telegram_hash(self) -> None:
        payload = {"fatigue_chronic": True, "amenorrhea": False}
        blob, ver = self.cipher.encrypt_json(payload, aad="reds:athlete1:scr1")
        self.assertEqual(ver, "v1")
        self.assertNotIn(b"fatigue_chronic", blob)
        self.assertEqual(self.cipher.decrypt_json(blob, "reds:athlete1:scr1", ver), payload)

        # Tampered AAD (cross-athlete replay attack) must fail
        with self.assertRaises(DecryptionError):
            self.cipher.decrypt_json(blob, "reds:athlete2:scr1", ver)

        # Tampered ciphertext byte must fail
        tampered = bytearray(blob)
        tampered[-1] ^= 0xFF
        with self.assertRaises(DecryptionError):
            self.cipher.decrypt_json(bytes(tampered), "reds:athlete1:scr1", ver)

        # Wrong key version must fail
        with self.assertRaises(DecryptionError):
            self.cipher.decrypt_json(blob, "reds:athlete1:scr1", "v2")

        h1 = hash_telegram_user_id(123456789, b"super-secret-pepper-32-bytes!!!!")
        h2 = hash_telegram_user_id(123456789, b"super-secret-pepper-32-bytes!!!!")
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)

    @pytest.mark.req("TR-02", "ADR-004")
    def test_zero_lookahead_obs_date_and_input_cutoff_ts(self) -> None:
        aid = uuid4()
        t0 = datetime(2026, 5, 1, 10, 0, tzinfo=UTC)
        t_late = datetime(2026, 5, 1, 18, 0, tzinfo=UTC)
        t_next = datetime(2026, 5, 2, 8, 0, tzinfo=UTC)
        self.repo.create_athlete(aid, "UTC", t0)

        # Valid on-time record on day T
        self.repo.save_bodyweight(DailyBodyweightObs(aid, date(2026, 5, 1), t0, 80.0))
        # Late-recorded record on day T (recorded_at > input_cutoff_ts)
        self.repo.save_bodyweight(DailyBodyweightObs(aid, date(2026, 5, 1), t_late, 79.5))
        # Future day T+1 record (obs_date > as_of_date)
        self.repo.save_bodyweight(DailyBodyweightObs(aid, date(2026, 5, 2), t_next, 79.0))

        visible_at_noon = self.repo.list_bodyweights(
            aid, as_of_date=date(2026, 5, 1), input_cutoff_ts=datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
        )
        self.assertEqual(len(visible_at_noon), 1)
        self.assertEqual(visible_at_noon[0].weight_kg, 80.0)

        visible_next_day = self.repo.list_bodyweights(
            aid, as_of_date=date(2026, 5, 2), input_cutoff_ts=datetime(2026, 5, 2, 23, 59, tzinfo=UTC)
        )
        self.assertEqual(len(visible_next_day), 3)

    @pytest.mark.req("NFR-006", "TR-05")
    def test_athlete_isolation_encrypted_reds_export_and_hard_delete(self) -> None:
        a1, a2 = uuid4(), uuid4()
        ts = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
        self.repo.create_athlete(a1, "Europe/Moscow", ts)
        self.repo.create_athlete(a2, "UTC", ts)

        p1 = AthleteProfile(
            a1, 28, BiologicalSex.MALE, 180.0, 80.0, 24,
            TrainingGoal.POWERBUILDING, NutritionGoal.FAT_LOSS, NutritionMode.FULL, 4, ts
        )
        self.repo.save_profile(p1, date(2026, 5, 1))
        self.repo.save_nutrition(
            DailyNutritionObs(a1, date(2026, 5, 1), ts, NutritionMode.FULL, 2200.0, 165.0, 65.0, 240.0)
        )
        self.repo.save_reds_screening(
            REDsScreeningObs(uuid4(), a1, date(2026, 5, 1), ts, positive_flags_count=2),
            {"q1_fatigue": True, "q2_injury": True},
        )

        # Athlete 2 cannot see Athlete 1's data
        self.assertIsNone(self.repo.get_latest_profile(a2, date(2026, 5, 1), ts))
        self.assertEqual(self.repo.list_nutrition(a2, date(2026, 5, 1), ts), [])
        self.assertIsNone(self.repo.get_latest_reds_screening(a2, date(2026, 5, 1), ts))

        # Raw DB stores encrypted bytes, not plaintext
        raw_blob = self.conn.execute(
            "SELECT answers_encrypted FROM reds_screenings WHERE athlete_id = ?", (str(a1),)
        ).fetchone()[0]
        self.assertNotIn(b"q1_fatigue", raw_blob)

        # Export decrypts REDs for athlete 1
        bundle = self.repo.export_athlete_bundle(a1)
        self.assertEqual(len(bundle["reds_screenings"]), 1)  # type: ignore[arg-type]
        self.assertEqual(bundle["reds_screenings"][0]["answers"]["q1_fatigue"], True)  # type: ignore[index]

        # Hard delete cascades all athlete 1 rows while preserving athlete 2
        self.assertTrue(self.repo.hard_delete_athlete(a1))
        self.assertIsNone(self.repo.get_athlete_timezone(a1))
        self.assertEqual(self.repo.get_athlete_timezone(a2), "UTC")
        rem = self.conn.execute(
            "SELECT COUNT(*) FROM reds_screenings WHERE athlete_id = ?", (str(a1),)
        ).fetchone()[0]
        self.assertEqual(rem, 0)


if __name__ == "__main__":
    unittest.main()
