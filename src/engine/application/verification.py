"""Deferred Decision Verification Service (Stage 8, T-07.5).

Covers FR-017 (closed-loop verification of past recommendations after 1-4 weeks)
and AC-005 (evaluating whether weight/strength/recovery moved in the expected direction).
"""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID

from engine.application.ports import DataRepositoryPort
from engine.domain.models.observations import QCStatus


@dataclass(frozen=True, slots=True)
class VerificationRecord:
    """Summary of one completed deferred verification."""

    verification_id: UUID
    proposal_id: UUID
    rule_id: str
    horizon_days: int
    outcome_status: str
    expected_outcome: dict[str, object]
    observed_outcome: dict[str, object]
    notes: str


class DecisionVerificationService:
    """Evaluates accepted/auto-applied recommendations after 14-28 days (Stage 8)."""

    def __init__(self, repo: DataRepositoryPort) -> None:
        self._repo = repo

    def verify_due_decisions(
        self,
        athlete_id: UUID,
        as_of_date: date,
        input_cutoff_ts: datetime,
        default_horizon_days: int = 14,
    ) -> list[VerificationRecord]:
        """Verify all eligible past proposals whose horizon has elapsed by as_of_date."""
        if not (7 <= default_horizon_days <= 56):
            raise ValueError("default_horizon_days must be in [7, 56]")

        recommendations = self._repo.list_recommendations(athlete_id)
        existing = self._repo.list_decision_verifications(athlete_id)
        already_verified = {
            (str(v["proposal_id"]), int(v["horizon_days"])) for v in existing  # type: ignore[arg-type]
        }

        bodyweights = [
            b
            for b in self._repo.list_bodyweights(athlete_id, as_of_date, input_cutoff_ts)
            if b.qc_status not in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}
        ]
        recovery = self._repo.list_recovery(athlete_id, as_of_date, input_cutoff_ts)

        created: list[VerificationRecord] = []
        for rec in recommendations:
            if rec["user_status"] not in {"accepted", "auto_applied"}:
                continue
            rule_id = str(rec["rule_id"])
            if rule_id not in {"D4", "D5", "D6", "D8"}:
                continue

            prop_id = UUID(str(rec["proposal_id"]))
            prop_date = date.fromisoformat(str(rec["as_of_date"]))
            horizon = 14 if rule_id in {"D6", "D8"} else default_horizon_days
            if (as_of_date - prop_date).days < horizon:
                continue
            if (str(prop_id), horizon) in already_verified:
                continue

            params = json.loads(str(rec["parameters_json"]))
            if rule_id == "D8":
                expected, observed, status, notes = self._verify_d8_nutrition(
                    prop_date, horizon, params, bodyweights
                )
            else:
                expected, observed, status, notes = self._verify_training_recovery(
                    prop_date, horizon, rule_id, recovery
                )

            vid = self._repo.save_decision_verification(
                proposal_id=prop_id,
                athlete_id=athlete_id,
                verified_on=as_of_date,
                horizon_days=horizon,
                expected_outcome=expected,
                observed_outcome=observed,
                outcome_status=status,
                notes=notes,
            )
            created.append(
                VerificationRecord(
                    verification_id=vid,
                    proposal_id=prop_id,
                    rule_id=rule_id,
                    horizon_days=horizon,
                    outcome_status=status,
                    expected_outcome=expected,
                    observed_outcome=observed,
                    notes=notes,
                )
            )
        return created

    @staticmethod
    def _verify_d8_nutrition(
        prop_date: date,
        horizon: int,
        params: dict[str, object],
        bodyweights: list[object],
    ) -> tuple[dict[str, object], dict[str, object], str, str]:
        delta_kcal = float(params.get("delta_kcal", 0.0))  # type: ignore[arg-type]
        expected_dir = "down" if delta_kcal < 0 else ("up" if delta_kcal > 0 else "stable")
        expected: dict[str, object] = {
            "delta_kcal": delta_kcal,
            "expected_weight_direction": expected_dir,
        }

        pre_vals = [
            b.weight_kg  # type: ignore[attr-defined]
            for b in bodyweights
            if prop_date - timedelta(days=6) <= b.obs_date <= prop_date  # type: ignore[attr-defined]
        ]
        post_end = prop_date + timedelta(days=horizon)
        post_vals = [
            b.weight_kg  # type: ignore[attr-defined]
            for b in bodyweights
            if post_end - timedelta(days=6) <= b.obs_date <= post_end  # type: ignore[attr-defined]
        ]

        if len(pre_vals) < 2 or len(post_vals) < 2:
            return (
                expected,
                {"pre_n": len(pre_vals), "post_n": len(post_vals)},
                "insufficient_data",
                "Недостаточно взвешиваний для проверки результата D8.",
            )

        pre_med = statistics.median(pre_vals)
        post_med = statistics.median(post_vals)
        delta_kg = round(post_med - pre_med, 3)
        observed: dict[str, object] = {
            "pre_median_kg": round(pre_med, 3),
            "post_median_kg": round(post_med, 3),
            "delta_kg": delta_kg,
        }

        if expected_dir == "down":
            status = "matched" if delta_kg <= -0.15 else ("partial" if delta_kg < 0.05 else "diverged")
        elif expected_dir == "up":
            status = "matched" if delta_kg >= 0.15 else ("partial" if delta_kg > -0.05 else "diverged")
        else:
            status = "matched" if abs(delta_kg) <= 0.35 else "diverged"

        return expected, observed, status, f"D8 {horizon}d verification: delta_kg={delta_kg:+.3f}."

    @staticmethod
    def _verify_training_recovery(
        prop_date: date,
        horizon: int,
        rule_id: str,
        recovery: list[object],
    ) -> tuple[dict[str, object], dict[str, object], str, str]:
        expected: dict[str, object] = {"rule_id": rule_id, "expected_recovery_trend": "non_worsening"}
        pre = [
            r.fatigue  # type: ignore[attr-defined]
            for r in recovery
            if r.fatigue is not None  # type: ignore[attr-defined]
            and prop_date - timedelta(days=6) <= r.obs_date <= prop_date  # type: ignore[attr-defined]
        ]
        post_end = prop_date + timedelta(days=horizon)
        post = [
            r.fatigue  # type: ignore[attr-defined]
            for r in recovery
            if r.fatigue is not None  # type: ignore[attr-defined]
            and post_end - timedelta(days=6) <= r.obs_date <= post_end  # type: ignore[attr-defined]
        ]
        if len(pre) < 2 or len(post) < 2:
            return (
                expected,
                {"pre_n": len(pre), "post_n": len(post)},
                "insufficient_data",
                f"Недостаточно записей восстановления для проверки {rule_id}.",
            )
        pre_mean = statistics.mean(pre)
        post_mean = statistics.mean(post)
        diff = round(post_mean - pre_mean, 3)
        observed: dict[str, object] = {
            "pre_fatigue_mean": round(pre_mean, 3),
            "post_fatigue_mean": round(post_mean, 3),
            "delta_fatigue": diff,
        }
        status = "matched" if diff >= 0.25 else ("partial" if diff >= -0.1 else "diverged")
        return expected, observed, status, f"{rule_id} {horizon}d recovery delta={diff:+.3f}."
