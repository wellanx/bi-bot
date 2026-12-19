"""Boundary ports for I/O, repositories, and time injection (ADR-001, ADR-004)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Protocol, runtime_checkable
from uuid import UUID
from zoneinfo import ZoneInfo

from engine.domain.models.observations import (
    AthleteProfile,
    CardioSessionObs,
    ContextEventObs,
    DailyBodyweightObs,
    DailyNutritionObs,
    DailyRecoverySubjectiveObs,
    REDsScreeningObs,
    WorkoutSessionObs,
)
from engine.domain.models.state import (
    AthleteOperationalModesState,
    DecisionProposalDTO,
    EnergyBalanceState,
    RecoveryDomainState,
    StrengthDomainState,
)


@runtime_checkable
class Clock(Protocol):
    """Port for injecting current UTC timestamps and local dates into the application."""

    def now_utc(self) -> datetime:
        """Return the current timezone-aware UTC datetime."""
        ...

    def today_local(self, tz_name: str) -> date:
        """Return the current local calendar date for the given IANA timezone."""
        ...


class SystemClock:
    """Production system clock adapter."""

    def now_utc(self) -> datetime:
        return datetime.now(tz=UTC)

    def today_local(self, tz_name: str) -> date:
        return self.now_utc().astimezone(ZoneInfo(tz_name)).date()


class FixedClock:
    """Deterministic clock for Replay mode and testing (ADR-004)."""

    def __init__(self, fixed_utc: datetime) -> None:
        if fixed_utc.tzinfo is None:
            raise ValueError("fixed_utc must be timezone-aware")
        self._fixed_utc = fixed_utc.astimezone(UTC)

    def now_utc(self) -> datetime:
        return self._fixed_utc

    def today_local(self, tz_name: str) -> date:
        return self._fixed_utc.astimezone(ZoneInfo(tz_name)).date()


@runtime_checkable
class DataRepositoryPort(Protocol):
    """Storage port enforcing athlete_id isolation and (as_of_date, input_cutoff_ts) cutoff."""

    def create_athlete(
        self,
        athlete_id: UUID,
        timezone: str,
        created_at: datetime,
        telegram_user_hash: str | None = None,
    ) -> None: ...

    def get_athlete_timezone(self, athlete_id: UUID) -> str | None: ...

    def get_athlete_id_by_telegram_hash(self, telegram_user_hash: str) -> UUID | None: ...

    def save_profile(self, profile: AthleteProfile, effective_from: date) -> UUID: ...

    def get_latest_profile(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> AthleteProfile | None: ...

    def save_workout_session(self, session: WorkoutSessionObs) -> None: ...

    def list_workout_sessions(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[WorkoutSessionObs]: ...

    def save_bodyweight(self, obs: DailyBodyweightObs) -> UUID: ...

    def list_bodyweights(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[DailyBodyweightObs]: ...

    def save_nutrition(self, obs: DailyNutritionObs) -> UUID: ...

    def list_nutrition(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[DailyNutritionObs]: ...

    def save_recovery(self, obs: DailyRecoverySubjectiveObs) -> UUID: ...

    def list_recovery(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[DailyRecoverySubjectiveObs]: ...

    def save_cardio(self, obs: CardioSessionObs) -> None: ...

    def list_cardio(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[CardioSessionObs]: ...

    def save_context_event(self, obs: ContextEventObs) -> None: ...

    def list_context_events(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> list[ContextEventObs]: ...

    def save_reds_screening(
        self, obs: REDsScreeningObs, raw_answers: dict[str, object]
    ) -> None: ...

    def get_latest_reds_screening(
        self, athlete_id: UUID, as_of_date: date, input_cutoff_ts: datetime
    ) -> tuple[REDsScreeningObs, dict[str, object]] | None: ...

    def save_calculation_run(
        self,
        run_id: UUID,
        athlete_id: UUID,
        as_of_date: date,
        input_cutoff_ts: datetime,
        algo_version_set_json: str,
        is_replay: bool,
        created_at: datetime,
    ) -> None: ...

    def save_computed_states_and_proposals(
        self,
        run_id: UUID,
        athlete_id: UUID,
        as_of_date: date,
        strength_state: StrengthDomainState | None,
        energy_state: EnergyBalanceState | None,
        recovery_state: RecoveryDomainState | None,
        modes: AthleteOperationalModesState,
        proposals: Sequence[DecisionProposalDTO],
        is_replay: bool = False,
    ) -> None: ...

    def list_recommendations(
        self, athlete_id: UUID, as_of_date: date | None = None
    ) -> list[dict[str, object]]: ...

    def update_recommendation_status(
        self, athlete_id: UUID, proposal_id: UUID, new_status: str, decided_at: datetime
    ) -> bool: ...

    def update_observation_qc_status(
        self, athlete_id: UUID, table_name: str, obs_id: UUID, new_qc_status: str
    ) -> bool: ...

    def save_decision_verification(
        self,
        proposal_id: UUID,
        athlete_id: UUID,
        verified_on: date,
        horizon_days: int,
        expected_outcome: dict[str, object],
        observed_outcome: dict[str, object],
        outcome_status: str,
        notes: str | None = None,
    ) -> UUID: ...

    def list_decision_verifications(self, athlete_id: UUID) -> list[dict[str, object]]: ...

    def list_active_athletes(self) -> list[tuple[UUID, str]]: ...

    def export_athlete_bundle(self, athlete_id: UUID) -> dict[str, object]: ...

    def hard_delete_athlete(self, athlete_id: UUID) -> bool: ...
