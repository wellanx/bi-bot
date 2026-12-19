"""Application services for profile, confirmations, GDPR export (JSON/CSV), and hard delete (T-07.4).

Covers FR-001 (profile onboarding & updates), FR-002 (>4 MAD confirmation),
NFR-006 (JSON/CSV data portability and cascading hard delete).
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import date
from uuid import UUID
from zoneinfo import ZoneInfo

from engine.application.ports import Clock, DataRepositoryPort
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    NutritionGoal,
    NutritionMode,
    QCStatus,
    TrainingGoal,
)


@dataclass(frozen=True, slots=True)
class ConfirmationOutcome:
    """Result of confirming or rejecting a pending recommendation or quarantined outlier."""

    proposal_id: UUID
    new_status: str
    updated: bool


class ProfileService:
    """Manages athlete onboarding and append-only profile history (FR-001)."""

    def __init__(self, repo: DataRepositoryPort, clock: Clock) -> None:
        self._repo = repo
        self._clock = clock

    def register_athlete(
        self,
        athlete_id: UUID,
        timezone: str,
        age_years: int,
        sex: BiologicalSex,
        height_cm: float,
        weight_kg: float,
        training_experience_months: int,
        training_goal: TrainingGoal,
        nutrition_goal: NutritionGoal,
        nutrition_mode: NutritionMode,
        weekly_frequency: int,
        is_pregnant: bool = False,
        has_eating_disorder_history: bool = False,
        telegram_user_hash: str | None = None,
    ) -> AthleteProfile:
        # Validate IANA timezone explicitly (TR-04)
        ZoneInfo(timezone)
        now = self._clock.now_utc()
        today = self._clock.today_local(timezone)

        profile = AthleteProfile(
            athlete_id=athlete_id,
            age_years=age_years,
            sex=sex,
            height_cm=height_cm,
            weight_kg=weight_kg,
            training_experience_months=training_experience_months,
            training_goal=training_goal,
            nutrition_goal=nutrition_goal,
            nutrition_mode=nutrition_mode,
            weekly_frequency=weekly_frequency,
            recorded_at=now,
            is_pregnant=is_pregnant,
            has_eating_disorder_history=has_eating_disorder_history,
        )
        self._repo.create_athlete(
            athlete_id=athlete_id,
            timezone=timezone,
            created_at=now,
            telegram_user_hash=telegram_user_hash,
        )
        self._repo.save_profile(profile, effective_from=today)
        return profile

    def update_profile(self, profile: AthleteProfile, effective_from: date | None = None) -> UUID:
        tz = self._repo.get_athlete_timezone(profile.athlete_id)
        if tz is None:
            raise KeyError(f"Unknown athlete_id: {profile.athlete_id}")
        eff = effective_from or self._clock.today_local(tz)
        return self._repo.save_profile(profile, effective_from=eff)

    def get_current_profile(self, athlete_id: UUID) -> AthleteProfile | None:
        tz = self._repo.get_athlete_timezone(athlete_id)
        if tz is None:
            return None
        return self._repo.get_latest_profile(
            athlete_id=athlete_id,
            as_of_date=self._clock.today_local(tz),
            input_cutoff_ts=self._clock.now_utc(),
        )


class ConfirmationService:
    """Handles user confirmation/rejection of D2 (>4 MAD) and D4-D8 proposals (FR-002)."""

    def __init__(self, repo: DataRepositoryPort, clock: Clock) -> None:
        self._repo = repo
        self._clock = clock

    def decide_proposal(
        self, athlete_id: UUID, proposal_id: UUID, accept: bool
    ) -> ConfirmationOutcome:
        status = "accepted" if accept else "rejected"
        updated = self._repo.update_recommendation_status(
            athlete_id=athlete_id,
            proposal_id=proposal_id,
            new_status=status,
            decided_at=self._clock.now_utc(),
        )
        return ConfirmationOutcome(proposal_id=proposal_id, new_status=status, updated=updated)

    def resolve_quarantined_observation(
        self,
        athlete_id: UUID,
        table_name: str,
        obs_id: UUID,
        confirm_as_real: bool,
    ) -> bool:
        target_qc = QCStatus.CONFIRMED_OUTLIER if confirm_as_real else QCStatus.REJECTED
        return self._repo.update_observation_qc_status(
            athlete_id=athlete_id,
            table_name=table_name,
            obs_id=obs_id,
            new_qc_status=target_qc.value,
        )


class PrivacyPortabilityService:
    """Provides full JSON/CSV data export and cascading hard delete (NFR-006)."""

    def __init__(self, repo: DataRepositoryPort) -> None:
        self._repo = repo

    def export_json(self, athlete_id: UUID) -> str:
        bundle = self._repo.export_athlete_bundle(athlete_id)
        return json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True)

    def export_csv_tables(self, athlete_id: UUID) -> dict[str, str]:
        """Serialize each table in the athlete export bundle to RFC 4180 CSV text."""
        bundle = self._repo.export_athlete_bundle(athlete_id)
        csv_map: dict[str, str] = {}
        for key, value in bundle.items():
            if not isinstance(value, list):
                continue
            buf = io.StringIO()
            if value and isinstance(value[0], dict):
                fieldnames = list(value[0].keys())
                writer = csv.DictWriter(buf, fieldnames=fieldnames)
                writer.writeheader()
                for row in value:
                    clean_row = {
                        k: (
                            json.dumps(v, ensure_ascii=False, sort_keys=True)
                            if isinstance(v, (dict, list))
                            else v
                        )
                        for k, v in row.items()
                    }
                    writer.writerow(clean_row)
            csv_map[f"{key}.csv"] = buf.getvalue()
        return csv_map

    def hard_delete(self, athlete_id: UUID) -> bool:
        return self._repo.hard_delete_athlete(athlete_id)
