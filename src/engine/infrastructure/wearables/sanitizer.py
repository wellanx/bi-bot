"""BR-002 wearable import sanitizer and ADR-006 device epoch manager (T-09.1).

Covers FR-006, BR-002 (strictly drops tracker-estimated calories, REM/Deep sleep stages,
composite readiness/recovery/strain scores, and consumer BIA body fat %),
BR-003 (no silent interpolation), ADR-006 (device/firmware epoch isolation).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

ALLOWED_METRIC_KEYS: frozenset[str] = frozenset(
    {"steps", "hrv_rmssd_ms", "resting_hr_bpm", "sleep_duration_min"}
)

# Forbidden metric substrings per BR-002 (explicitly logged as stripped in SanitizationReport)
FORBIDDEN_METRIC_PATTERNS: tuple[str, ...] = (
    "calorie",
    "kcal",
    "energy_burned",
    "active_energy",
    "bmr",
    "rem",
    "deep_sleep",
    "light_sleep",
    "sleep_stage",
    "readiness",
    "recovery_score",
    "strain",
    "body_battery",
    "bia",
    "body_fat",
    "fat_mass",
    "muscle_mass",
)


@dataclass(frozen=True, slots=True)
class WearableDailyRecord:
    """Sanitized daily wearable observation strictly obeying BR-002."""

    obs_date: date
    vendor: str
    device_model: str
    firmware_version: str
    steps: int | None = None
    hrv_rmssd_ms: float | None = None
    resting_hr_bpm: float | None = None
    sleep_duration_min: int | None = None

    def __post_init__(self) -> None:
        if self.steps is not None and self.steps < 0:
            raise ValueError(f"steps must be >= 0, got {self.steps}")
        if self.hrv_rmssd_ms is not None and self.hrv_rmssd_ms <= 0.0:
            raise ValueError(f"hrv_rmssd_ms must be > 0, got {self.hrv_rmssd_ms}")
        if self.resting_hr_bpm is not None and not (25.0 <= self.resting_hr_bpm <= 220.0):
            raise ValueError(f"resting_hr_bpm out of bounds: {self.resting_hr_bpm}")
        if self.sleep_duration_min is not None and not (0 <= self.sleep_duration_min <= 1440):
            raise ValueError(f"sleep_duration_min out of bounds: {self.sleep_duration_min}")


@dataclass(frozen=True, slots=True)
class SanitizationReport:
    """Audit report of a single sanitized wearable payload."""

    record: WearableDailyRecord
    stripped_forbidden_keys: tuple[str, ...]
    stripped_unknown_keys: tuple[str, ...]


def _is_forbidden_key(key: str) -> bool:
    low = key.strip().lower()
    return any(pat in low for pat in FORBIDDEN_METRIC_PATTERNS)


def sanitize_wearable_payload(
    raw_payload: Mapping[str, Any],
    *,
    obs_date: date,
    vendor: str,
    device_model: str = "unknown",
    firmware_version: str = "unknown",
) -> SanitizationReport:
    """Apply strict BR-002 allow-list sanitization to a normalized vendor payload."""
    stripped_forbidden: list[str] = []
    stripped_unknown: list[str] = []
    kept: dict[str, Any] = {}

    for key, val in raw_payload.items():
        if key in ALLOWED_METRIC_KEYS:
            if val is not None:
                kept[key] = val
        elif _is_forbidden_key(key):
            stripped_forbidden.append(key)
        else:
            stripped_unknown.append(key)

    steps = int(round(float(kept["steps"]))) if "steps" in kept else None
    hrv = round(float(kept["hrv_rmssd_ms"]), 2) if "hrv_rmssd_ms" in kept else None
    rhr = round(float(kept["resting_hr_bpm"]), 1) if "resting_hr_bpm" in kept else None
    sleep_min = int(round(float(kept["sleep_duration_min"]))) if "sleep_duration_min" in kept else None

    record = WearableDailyRecord(
        obs_date=obs_date,
        vendor=vendor.strip().lower(),
        device_model=device_model.strip().lower() or "unknown",
        firmware_version=firmware_version.strip().lower() or "unknown",
        steps=steps,
        hrv_rmssd_ms=hrv,
        resting_hr_bpm=rhr,
        sleep_duration_min=sleep_min,
    )
    return SanitizationReport(
        record=record,
        stripped_forbidden_keys=tuple(sorted(stripped_forbidden)),
        stripped_unknown_keys=tuple(sorted(stripped_unknown)),
    )


class DeviceEpochManager:
    """Manages wearable data_source_epochs so cross-device baselines never mix (ADR-006)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._conn.row_factory = sqlite3.Row

    def resolve_epoch_id(
        self,
        athlete_id: UUID,
        vendor: str,
        device_model: str,
        firmware_version: str,
        obs_date: date,
        recorded_at: datetime,
    ) -> tuple[UUID, bool]:
        """Return active wearable epoch_id, opening a new epoch if device/firmware changed.

        Returns (epoch_id, opened_new_epoch).
        """
        source_sig = f"{vendor.strip().lower()}:{device_model.strip().lower()}:{firmware_version.strip().lower()}"
        row = self._conn.execute(
            """
            SELECT epoch_id, source_name FROM data_source_epochs
            WHERE athlete_id = ? AND domain = 'wearable' AND ended_on IS NULL
            ORDER BY started_on DESC, recorded_at DESC
            LIMIT 1
            """,
            (str(athlete_id),),
        ).fetchone()

        if row is not None and str(row["source_name"]) == source_sig:
            return UUID(str(row["epoch_id"])), False

        # Close previous open wearable epoch if device changed
        if row is not None:
            self._conn.execute(
                "UPDATE data_source_epochs SET ended_on = ? WHERE epoch_id = ?",
                (obs_date.isoformat(), str(row["epoch_id"])),
            )

        new_epoch_id = uuid4()
        self._conn.execute(
            """
            INSERT INTO data_source_epochs (
                epoch_id, athlete_id, domain, source_name, precision_tier,
                started_on, ended_on, recorded_at
            )
            VALUES (?, ?, 'wearable', ?, 'device_native', ?, NULL, ?)
            """,
            (
                str(new_epoch_id),
                str(athlete_id),
                source_sig,
                obs_date.isoformat(),
                recorded_at.astimezone(UTC).isoformat(),
            ),
        )
        self._conn.commit()
        return new_epoch_id, True
