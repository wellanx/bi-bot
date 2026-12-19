"""External wearable connectors behind ExternalImportAdapterPort (T-09.2).

Covers FR-006, BR-002, ADR-006, TR-06: Apple Health, Health Connect, Garmin, Oura, WHOOP.
Every connector normalizes vendor payloads and passes them through the BR-002 sanitizer
so forbidden metrics (calories, sleep stages, composite readiness/strain, BIA) are never stored.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol, runtime_checkable
from uuid import UUID, uuid4

from engine.infrastructure.wearables.sanitizer import (
    DeviceEpochManager,
    SanitizationReport,
    sanitize_wearable_payload,
)


@runtime_checkable
class ExternalImportAdapterPort(Protocol):
    """Port isolating vendor-specific wearable export formats (TR-06)."""

    vendor_name: str

    def parse_daily_payload(self, raw_item: Mapping[str, Any]) -> SanitizationReport: ...


def _parse_date(val: Any) -> date:
    return date.fromisoformat(str(val)[:10])


class AppleHealthConnector:
    vendor_name = "apple_health"

    def parse_daily_payload(self, raw_item: Mapping[str, Any]) -> SanitizationReport:
        normalized: dict[str, Any] = {
            "steps": raw_item.get("stepCount"),
            "hrv_rmssd_ms": raw_item.get("heartRateVariabilitySDNN_or_RMSSD_ms")
            or raw_item.get("hrv_rmssd_ms"),
            "resting_hr_bpm": raw_item.get("restingHeartRate"),
            "sleep_duration_min": raw_item.get("sleepAnalysisAsleepMinutes"),
        }
        # Pass through any extra keys so the sanitizer explicitly audits and strips forbidden ones
        for k, v in raw_item.items():
            if k not in {
                "date",
                "deviceModel",
                "osVersion",
                "stepCount",
                "heartRateVariabilitySDNN_or_RMSSD_ms",
                "hrv_rmssd_ms",
                "restingHeartRate",
                "sleepAnalysisAsleepMinutes",
            }:
                normalized[k] = v

        return sanitize_wearable_payload(
            normalized,
            obs_date=_parse_date(raw_item["date"]),
            vendor=self.vendor_name,
            device_model=str(raw_item.get("deviceModel", "apple_watch")),
            firmware_version=str(raw_item.get("osVersion", "unknown")),
        )


class HealthConnectConnector:
    vendor_name = "health_connect"

    def parse_daily_payload(self, raw_item: Mapping[str, Any]) -> SanitizationReport:
        normalized: dict[str, Any] = {
            "steps": raw_item.get("steps_count"),
            "hrv_rmssd_ms": raw_item.get("heart_rate_variability_rmssd_ms"),
            "resting_hr_bpm": raw_item.get("resting_heart_rate_bpm"),
            "sleep_duration_min": raw_item.get("sleep_session_duration_min"),
        }
        for k, v in raw_item.items():
            if k not in {
                "obs_date",
                "device_model",
                "firmware",
                "steps_count",
                "heart_rate_variability_rmssd_ms",
                "resting_heart_rate_bpm",
                "sleep_session_duration_min",
            }:
                normalized[k] = v

        return sanitize_wearable_payload(
            normalized,
            obs_date=_parse_date(raw_item["obs_date"]),
            vendor=self.vendor_name,
            device_model=str(raw_item.get("device_model", "android_wearable")),
            firmware_version=str(raw_item.get("firmware", "unknown")),
        )


class GarminConnector:
    vendor_name = "garmin"

    def parse_daily_payload(self, raw_item: Mapping[str, Any]) -> SanitizationReport:
        sleep_sec = raw_item.get("sleepingSeconds")
        normalized: dict[str, Any] = {
            "steps": raw_item.get("totalSteps"),
            "hrv_rmssd_ms": raw_item.get("hrvLastNightAvgMs"),
            "resting_hr_bpm": raw_item.get("restingHeartRateInBeatsPerMinute"),
            "sleep_duration_min": round(float(sleep_sec) / 60.0) if sleep_sec is not None else None,
        }
        for k, v in raw_item.items():
            if k not in {
                "calendarDate",
                "deviceName",
                "firmwareVersion",
                "totalSteps",
                "hrvLastNightAvgMs",
                "restingHeartRateInBeatsPerMinute",
                "sleepingSeconds",
            }:
                normalized[k] = v

        return sanitize_wearable_payload(
            normalized,
            obs_date=_parse_date(raw_item["calendarDate"]),
            vendor=self.vendor_name,
            device_model=str(raw_item.get("deviceName", "garmin_watch")),
            firmware_version=str(raw_item.get("firmwareVersion", "unknown")),
        )


class OuraConnector:
    vendor_name = "oura"

    def parse_daily_payload(self, raw_item: Mapping[str, Any]) -> SanitizationReport:
        sleep_sec = raw_item.get("total_sleep_duration")
        normalized: dict[str, Any] = {
            "steps": raw_item.get("steps"),
            "hrv_rmssd_ms": raw_item.get("average_hrv"),
            "resting_hr_bpm": raw_item.get("lowest_heart_rate"),
            "sleep_duration_min": round(float(sleep_sec) / 60.0) if sleep_sec is not None else None,
        }
        for k, v in raw_item.items():
            if k not in {
                "day",
                "ring_generation",
                "firmware",
                "steps",
                "average_hrv",
                "lowest_heart_rate",
                "total_sleep_duration",
            }:
                normalized[k] = v

        return sanitize_wearable_payload(
            normalized,
            obs_date=_parse_date(raw_item["day"]),
            vendor=self.vendor_name,
            device_model=str(raw_item.get("ring_generation", "oura_ring")),
            firmware_version=str(raw_item.get("firmware", "unknown")),
        )


class WhoopConnector:
    vendor_name = "whoop"

    def parse_daily_payload(self, raw_item: Mapping[str, Any]) -> SanitizationReport:
        sleep_ms = raw_item.get("sleep_duration_milli")
        normalized: dict[str, Any] = {
            "steps": raw_item.get("steps"),
            "hrv_rmssd_ms": raw_item.get("hrv_rmssd_milli"),
            "resting_hr_bpm": raw_item.get("resting_heart_rate"),
            "sleep_duration_min": round(float(sleep_ms) / 60000.0) if sleep_ms is not None else None,
        }
        for k, v in raw_item.items():
            if k not in {
                "date",
                "strap_model",
                "firmware",
                "steps",
                "hrv_rmssd_milli",
                "resting_heart_rate",
                "sleep_duration_milli",
            }:
                normalized[k] = v

        return sanitize_wearable_payload(
            normalized,
            obs_date=_parse_date(raw_item["date"]),
            vendor=self.vendor_name,
            device_model=str(raw_item.get("strap_model", "whoop_4")),
            firmware_version=str(raw_item.get("firmware", "unknown")),
        )


@dataclass(frozen=True, slots=True)
class IngestionSummary:
    imported_count: int
    epochs_opened: int
    total_forbidden_fields_stripped: int


class WearableIngestionService:
    """Ingests vendor payloads through ExternalImportAdapterPort + BR-002 + ADR-006 epochs."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._conn.row_factory = sqlite3.Row
        self._epochs = DeviceEpochManager(conn)

    def ingest_batch(
        self,
        athlete_id: UUID,
        connector: ExternalImportAdapterPort,
        raw_items: Sequence[Mapping[str, Any]],
        recorded_at: datetime,
    ) -> IngestionSummary:
        imported = 0
        epochs_opened = 0
        stripped_total = 0

        for item in raw_items:
            report = connector.parse_daily_payload(item)
            rec = report.record
            stripped_total += len(report.stripped_forbidden_keys)

            epoch_id, opened_new = self._epochs.resolve_epoch_id(
                athlete_id=athlete_id,
                vendor=rec.vendor,
                device_model=rec.device_model,
                firmware_version=rec.firmware_version,
                obs_date=rec.obs_date,
                recorded_at=recorded_at,
            )
            if opened_new:
                epochs_opened += 1

            self._conn.execute(
                """
                INSERT INTO wearable_daily_metrics (
                    metric_id, athlete_id, obs_date, recorded_at, epoch_id,
                    steps, hrv_rmssd_ms, resting_hr_bpm, sleep_duration_min
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    str(athlete_id),
                    rec.obs_date.isoformat(),
                    recorded_at.astimezone(UTC).isoformat(),
                    str(epoch_id),
                    rec.steps,
                    rec.hrv_rmssd_ms,
                    rec.resting_hr_bpm,
                    rec.sleep_duration_min,
                ),
            )
            imported += 1

        self._conn.commit()
        return IngestionSummary(
            imported_count=imported,
            epochs_opened=epochs_opened,
            total_forbidden_fields_stripped=stripped_total,
        )

    def list_metrics(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT * FROM wearable_daily_metrics
            WHERE athlete_id = ? AND obs_date <= ? AND recorded_at <= ?
            ORDER BY obs_date ASC, recorded_at ASC
            """,
            (str(athlete_id), as_of_date.isoformat(), input_cutoff_ts.astimezone(UTC).isoformat()),
        ).fetchall()
        return [dict(r) for r in rows]
