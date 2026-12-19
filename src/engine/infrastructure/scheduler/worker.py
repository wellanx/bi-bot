"""Lightweight PostgreSQL advisory-lock scheduler with per-athlete timezone handling (T-07.6).

Covers ADR-002 (no Redis/Celery in MVP; pg_advisory_lock coordination) and
TR-04 (local obs_date bound to athletes.timezone).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from typing import Protocol, runtime_checkable
from uuid import UUID
from zoneinfo import ZoneInfo

from engine.application.pipeline import AnalyticalPipelineOrchestrator, PipelineRequest
from engine.application.ports import Clock, DataRepositoryPort
from engine.application.verification import DecisionVerificationService


def derive_lock_key(job_name: str, athlete_id: UUID, local_date: date) -> int:
    """Derive a deterministic signed 63-bit integer key for pg_try_advisory_lock."""
    raw = f"{job_name}:{athlete_id}:{local_date.isoformat()}".encode()
    digest = hashlib.sha256(raw).digest()
    return int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)


@runtime_checkable
class AdvisoryLockPort(Protocol):
    """Port for distributed non-blocking advisory locking."""

    def try_acquire(self, lock_key: int) -> bool: ...

    def release(self, lock_key: int) -> None: ...


class PostgresAdvisoryLock:
    """PostgreSQL session-level advisory lock adapter (ADR-002)."""

    def __init__(self, pg_connection: object) -> None:
        self._conn = pg_connection

    def try_acquire(self, lock_key: int) -> bool:
        cur = self._conn.execute("SELECT pg_try_advisory_lock(%s)", (lock_key,))  # type: ignore[attr-defined]
        row = cur.fetchone()
        return bool(row and row[0])

    def release(self, lock_key: int) -> None:
        self._conn.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))  # type: ignore[attr-defined]


class InMemoryAdvisoryLock:
    """Thread/process-local advisory lock implementation for deterministic tests."""

    def __init__(self) -> None:
        self._held: set[int] = set()

    def try_acquire(self, lock_key: int) -> bool:
        if lock_key in self._held:
            return False
        self._held.add(lock_key)
        return True

    def release(self, lock_key: int) -> None:
        self._held.discard(lock_key)


@dataclass(frozen=True, slots=True)
class SchedulerTickReport:
    """Summary of one scheduler tick across all active athletes."""

    executed_athlete_ids: tuple[UUID, ...]
    skipped_timezone_count: int
    skipped_locked_count: int
    verifications_created: int


class TimezoneAwareScheduler:
    """Runs daily pipeline + Stage 8 verification at each athlete's local target hour (TR-04)."""

    def __init__(
        self,
        repo: DataRepositoryPort,
        clock: Clock,
        lock: AdvisoryLockPort,
        orchestrator: AnalyticalPipelineOrchestrator,
        verifier: DecisionVerificationService,
        target_local_hour: int = 22,
    ) -> None:
        if not (0 <= target_local_hour <= 23):
            raise ValueError("target_local_hour must be in 0..23")
        self._repo = repo
        self._clock = clock
        self._lock = lock
        self._orchestrator = orchestrator
        self._verifier = verifier
        self._target_local_hour = target_local_hour

    def tick(self) -> SchedulerTickReport:
        """Evaluate all active athletes and run daily pipeline for those at target_local_hour."""
        now_utc = self._clock.now_utc()
        executed: list[UUID] = []
        skipped_tz = 0
        skipped_lock = 0
        verifications_total = 0

        for athlete_id, tz_name in self._repo.list_active_athletes():
            local_now = now_utc.astimezone(ZoneInfo(tz_name))
            if local_now.hour != self._target_local_hour:
                skipped_tz += 1
                continue

            local_date = local_now.date()
            lock_key = derive_lock_key("daily_pipeline", athlete_id, local_date)
            if not self._lock.try_acquire(lock_key):
                skipped_lock += 1
                continue

            try:
                self._orchestrator.run(
                    PipelineRequest(
                        athlete_id=athlete_id,
                        as_of_date=local_date,
                        input_cutoff_ts=now_utc,
                        is_replay=False,
                    )
                )
                verifs = self._verifier.verify_due_decisions(
                    athlete_id=athlete_id,
                    as_of_date=local_date,
                    input_cutoff_ts=now_utc,
                )
                verifications_total += len(verifs)
                executed.append(athlete_id)
            finally:
                self._lock.release(lock_key)

        return SchedulerTickReport(
            executed_athlete_ids=tuple(executed),
            skipped_timezone_count=skipped_tz,
            skipped_locked_count=skipped_lock,
            verifications_created=verifications_total,
        )
