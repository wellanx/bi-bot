"""Integration tests for BR-002 wearable sanitizer, ADR-006 epochs, and 5 connectors (T-09.1, T-09.2).

Covers FR-006, BR-002, BR-003, ADR-006, TR-06.
"""

from __future__ import annotations

import sqlite3
import unittest
from datetime import UTC, date, datetime
from uuid import uuid4

from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import AEADCipher, KeyRing
from engine.infrastructure.wearables import (
    AppleHealthConnector,
    GarminConnector,
    HealthConnectConnector,
    OuraConnector,
    WearableIngestionService,
    WhoopConnector,
)
from tests.markers import pytest


class TestWearablesImport(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)
        seed_catalog_and_versions_dbapi(self.conn)
        self.repo = SQLiteDataRepository(self.conn, AEADCipher(KeyRing("v1", {"v1": b"\x99" * 32})))
        self.now = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)
        self.athlete_id = uuid4()
        self.repo.create_athlete(self.athlete_id, "Europe/Moscow", self.now)
        self.svc = WearableIngestionService(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    @pytest.mark.req("FR-006", "BR-002", "TR-06")
    def test_all_five_connectors_strip_forbidden_br002_metrics(self) -> None:
        samples = [
            (
                AppleHealthConnector(),
                {
                    "date": "2026-12-10",
                    "deviceModel": "watch_s9",
                    "osVersion": "11.1",
                    "stepCount": 9450,
                    "hrv_rmssd_ms": 64.2,
                    "restingHeartRate": 54,
                    "sleepAnalysisAsleepMinutes": 430,
                    "activeEnergyBurned_kcal": 620,  # FORBIDDEN
                    "remSleepMinutes": 95,  # FORBIDDEN
                },
            ),
            (
                HealthConnectConnector(),
                {
                    "obs_date": "2026-12-11",
                    "device_model": "pixel_watch_3",
                    "firmware": "5.0",
                    "steps_count": 10200,
                    "heart_rate_variability_rmssd_ms": 61.5,
                    "resting_heart_rate_bpm": 55,
                    "sleep_session_duration_min": 420,
                    "total_calories_burned": 2750,  # FORBIDDEN
                    "readiness_score": 82,  # FORBIDDEN
                },
            ),
            (
                GarminConnector(),
                {
                    "calendarDate": "2026-12-12",
                    "deviceName": "fenix_8",
                    "firmwareVersion": "12.22",
                    "totalSteps": 11500,
                    "hrvLastNightAvgMs": 66.0,
                    "restingHeartRateInBeatsPerMinute": 52,
                    "sleepingSeconds": 26400,
                    "activeKilocalories": 810,  # FORBIDDEN
                    "body_battery": 78,  # FORBIDDEN
                    "deep_sleep_seconds": 5400,  # FORBIDDEN
                },
            ),
            (
                OuraConnector(),
                {
                    "day": "2026-12-13",
                    "ring_generation": "gen4",
                    "firmware": "2.1",
                    "steps": 8800,
                    "average_hrv": 68.4,
                    "lowest_heart_rate": 51,
                    "total_sleep_duration": 25800,
                    "readiness_score": 88,  # FORBIDDEN
                    "active_calories": 490,  # FORBIDDEN
                },
            ),
            (
                WhoopConnector(),
                {
                    "date": "2026-12-14",
                    "strap_model": "whoop_4",
                    "firmware": "41.1",
                    "steps": 9100,
                    "hrv_rmssd_milli": 70.1,
                    "resting_heart_rate": 50,
                    "sleep_duration_milli": 27000000,
                    "recovery_score": 76,  # FORBIDDEN
                    "strain": 14.2,  # FORBIDDEN
                    "kilocalories": 2680,  # FORBIDDEN
                },
            ),
        ]

        for conn_adapter, raw in samples:
            rep = conn_adapter.parse_daily_payload(raw)
            self.assertGreaterEqual(len(rep.stripped_forbidden_keys), 2)
            self.assertIsNotNone(rep.record.steps)
            self.assertIsNotNone(rep.record.hrv_rmssd_ms)

    @pytest.mark.req("FR-006", "BR-002", "ADR-006")
    def test_device_change_opens_new_epoch_and_enforces_zero_lookahead(self) -> None:
        garmin = GarminConnector()
        oura = OuraConnector()

        s1 = self.svc.ingest_batch(
            self.athlete_id,
            garmin,
            [
                {
                    "calendarDate": "2026-12-10",
                    "deviceName": "fenix_8",
                    "firmwareVersion": "12.22",
                    "totalSteps": 9000,
                    "hrvLastNightAvgMs": 62.0,
                    "restingHeartRateInBeatsPerMinute": 54,
                    "sleepingSeconds": 25200,
                    "activeKilocalories": 700,
                },
                {
                    "calendarDate": "2026-12-11",
                    "deviceName": "fenix_8",
                    "firmwareVersion": "12.22",
                    "totalSteps": 10500,
                    "hrvLastNightAvgMs": 64.0,
                    "restingHeartRateInBeatsPerMinute": 53,
                    "sleepingSeconds": 26100,
                    "body_battery": 81,
                },
            ],
            recorded_at=self.now,
        )
        self.assertEqual(s1.imported_count, 2)
        self.assertEqual(s1.epochs_opened, 1)
        self.assertEqual(s1.total_forbidden_fields_stripped, 2)

        # Switch to Oura Ring -> MUST open a new epoch_id (ADR-006)
        s2 = self.svc.ingest_batch(
            self.athlete_id,
            oura,
            [
                {
                    "day": "2026-12-15",
                    "ring_generation": "gen4",
                    "firmware": "2.1",
                    "steps": 8400,
                    "average_hrv": 75.0,
                    "lowest_heart_rate": 50,
                    "total_sleep_duration": 27000,
                    "readiness_score": 85,
                }
            ],
            recorded_at=self.now,
        )
        self.assertEqual(s2.epochs_opened, 1)

        rows = self.svc.list_metrics(self.athlete_id, date(2026, 12, 15), self.now)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["epoch_id"], rows[1]["epoch_id"])
        self.assertNotEqual(rows[1]["epoch_id"], rows[2]["epoch_id"])

        # Zero-lookahead: querying as_of_date = 2026-12-11 excludes 2026-12-15
        rows_cut = self.svc.list_metrics(self.athlete_id, date(2026, 12, 11), self.now)
        self.assertEqual(len(rows_cut), 2)


if __name__ == "__main__":
    unittest.main()
