"""8-stage Analytical Pipeline Orchestrator and deterministic Replay mode (T-07.3).

Covers NFR-001 (deterministic reproducibility), ADR-004 (obs_date <= as_of_date AND
recorded_at <= input_cutoff_ts, is_replay isolation), BR-001 (D9 Priority #1),
NFR-008 (causal_lint enforcement before persistence).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from engine.application.ports import Clock, DataRepositoryPort
from engine.domain.catalog import ExerciseCatalog, load_canonical_catalog
from engine.domain.config import AlgorithmVersionSet, build_default_v1_0_0
from engine.domain.decisions.explainability import audit_proposal_causal_hygiene
from engine.domain.decisions.guardrails import (
    apply_guardrail_vetos,
    evaluate_guardrails_and_modes,
)
from engine.domain.decisions.nutrition_rules import evaluate_d8_nutrition_adjustment
from engine.domain.decisions.plateau_deload import (
    evaluate_d5_plateau_detector,
    evaluate_d6_reactive_deload,
)
from engine.domain.decisions.training_rules import evaluate_d1_starting_plan
from engine.domain.models.observations import (
    AthleteProfile,
    DailyBodyweightObs,
    DailyNutritionObs,
    QCStatus,
    WorkoutSessionObs,
)
from engine.domain.models.state import (
    DataQualityState,
    DecisionProposalDTO,
    EnergyBalanceState,
    NutritionOperationalMode,
    OperationalModes,
    RecoveryDomainState,
    StrengthDomainState,
    TrainingOperationalMode,
)
from engine.domain.services.nutrition_engine import (
    NutritionEvaluationResult,
    evaluate_nutrition_domain_state,
)
from engine.domain.services.recovery_monitor import evaluate_recovery_domain_state
from engine.domain.services.strength_state import (
    AnchorSeriesConfig,
    evaluate_strength_domain_state,
)


@dataclass(frozen=True, slots=True)
class PipelineRequest:
    """Input parameters for a single causal pipeline execution."""

    athlete_id: UUID
    as_of_date: date
    input_cutoff_ts: datetime
    is_replay: bool = False
    anchor_configs: tuple[AnchorSeriesConfig, ...] = ()
    current_calorie_target_kcal: float | None = None
    current_protein_target_g: float | None = None
    current_fat_target_g: float | None = None


@dataclass(frozen=True, slots=True)
class PipelineResult:
    """Outputs and deterministic digest of an 8-stage pipeline execution."""

    run_id: UUID
    athlete_id: UUID
    as_of_date: date
    input_cutoff_ts: datetime
    is_replay: bool
    algo_semver: str
    strength_state: StrengthDomainState
    recovery_state: RecoveryDomainState
    nutrition_eval: NutritionEvaluationResult
    data_quality: DataQualityState
    operational_modes: OperationalModes
    proposals: tuple[DecisionProposalDTO, ...]
    digest_sha256: str


def _compute_data_quality(
    as_of_date: date,
    bodyweights: Sequence[DailyBodyweightObs],
    nutrition: Sequence[DailyNutritionObs],
    sessions: Sequence[WorkoutSessionObs],
) -> tuple[DataQualityState, int, int]:
    """Compute 14-day completeness, weekend MNAR flag, days_tracked, and completed_sessions."""
    window_start = as_of_date - timedelta(days=13)
    valid_bw_dates = {
        b.obs_date
        for b in bodyweights
        if b.obs_date <= as_of_date and b.qc_status not in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}
    }
    valid_nutr_dates = {
        n.obs_date
        for n in nutrition
        if n.obs_date <= as_of_date and n.qc_status not in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}
    }
    bw_14d = sum(1 for d in valid_bw_dates if d >= window_start)
    nutr_14d = sum(1 for d in valid_nutr_dates if d >= window_start)

    # Detect weekend MNAR: >= 6 weekday logs in 14d but 0 weekend logs (Sat/Sun)
    weekday_nutr = sum(1 for d in valid_nutr_dates if d >= window_start and d.weekday() < 5)
    weekend_nutr = sum(1 for d in valid_nutr_dates if d >= window_start and d.weekday() >= 5)
    weekend_mnar = weekday_nutr >= 6 and weekend_nutr == 0

    past_sessions = [s for s in sessions if s.obs_date <= as_of_date]
    days_since_last = (
        (as_of_date - max(s.obs_date for s in past_sessions)).days if past_sessions else None
    )

    all_dates = valid_bw_dates | valid_nutr_dates | {s.obs_date for s in past_sessions}
    days_tracked = (as_of_date - min(all_dates)).days + 1 if all_dates else 0

    dq = DataQualityState(
        as_of_date=as_of_date,
        completeness_14d=round((bw_14d + nutr_14d) / 28.0, 4),
        completeness_28d=round(
            (
                sum(1 for d in valid_bw_dates if d >= as_of_date - timedelta(days=27))
                + sum(1 for d in valid_nutr_dates if d >= as_of_date - timedelta(days=27))
            )
            / 56.0,
            4,
        ),
        weight_obs_14d=bw_14d,
        nutrition_obs_14d=nutr_14d,
        weekend_mnar_flag=weekend_mnar,
        days_since_last_workout=days_since_last,
    )
    return dq, days_tracked, len(past_sessions)


def _compute_deterministic_digest(
    as_of_date: date,
    algo_semver: str,
    strength_state: StrengthDomainState,
    energy_state: EnergyBalanceState,
    recovery_state: RecoveryDomainState,
    modes: OperationalModes,
    proposals: Sequence[DecisionProposalDTO],
) -> str:
    """Hash canonical computed state & decisions (excluding random run_id/proposal_id)."""
    payload = {
        "as_of_date": as_of_date.isoformat(),
        "algo_semver": algo_semver,
        "modes": {
            "phase": modes.phase.value,
            "training": modes.training_mode.value,
            "nutrition": modes.nutrition_mode.value,
            "hard_reasons": list(modes.hard_abstention_reasons),
            "safety_flags": list(modes.safety_flags),
        },
        "energy": {
            "weight_kg_mean": round(energy_state.weight_kg_mean, 4),
            "apparent_tdee_kcal": round(energy_state.apparent_tdee_kcal, 4),
            "p_ee": round(energy_state.p_ee, 4),
            "forecast_14d": round(energy_state.forecast_w_14d_kg, 4),
            "forecast_28d": round(energy_state.forecast_w_28d_kg, 4),
            "underreporting": energy_state.underreporting_suspect_flag,
            "scale_contradiction": energy_state.scale_contradiction_flag,
        },
        "strength_anchors": [
            {
                "code": a.exercise_code,
                "e1rm": a.e1rm_kg,
                "cusum": a.cusum_neg,
                "samples": a.sample_count,
            }
            for a in strength_state.anchors
        ],
        "recovery_channels": [
            {
                "name": c.channel_name,
                "zone": c.zone.value,
                "days": c.consecutive_days_in_zone,
            }
            for c in recovery_state.channels
        ],
        "proposals": [
            {
                "rule_id": p.rule_id.value,
                "action_code": p.action_code,
                "confidence": p.confidence.value,
                "parameters": dict(p.parameters),
                "causal_lint_passed": p.causal_lint_passed,
            }
            for p in proposals
        ],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class AnalyticalPipelineOrchestrator:
    """Executes the 8-stage analytical pipeline with strict causal cutoff and Replay support."""

    def __init__(
        self,
        repo: DataRepositoryPort,
        clock: Clock,
        catalog: ExerciseCatalog | None = None,
        config: AlgorithmVersionSet | None = None,
    ) -> None:
        self._repo = repo
        self._clock = clock
        self._catalog = catalog or load_canonical_catalog()
        self._config = config or build_default_v1_0_0()

    def run(self, request: PipelineRequest) -> PipelineResult:
        """Execute stages 1..7 synchronously and persist calculation_runs + states + audit."""
        # Stage 1: Causal data collection (obs_date <= as_of_date AND recorded_at <= input_cutoff_ts)
        profile: AthleteProfile | None = self._repo.get_latest_profile(
            request.athlete_id, request.as_of_date, request.input_cutoff_ts
        )
        if profile is None:
            raise ValueError(
                f"No active profile found for athlete {request.athlete_id} on {request.as_of_date}"
            )

        sessions = self._repo.list_workout_sessions(
            request.athlete_id, request.as_of_date, request.input_cutoff_ts
        )
        bodyweights = self._repo.list_bodyweights(
            request.athlete_id, request.as_of_date, request.input_cutoff_ts
        )
        nutrition = self._repo.list_nutrition(
            request.athlete_id, request.as_of_date, request.input_cutoff_ts
        )
        recovery_obs = self._repo.list_recovery(
            request.athlete_id, request.as_of_date, request.input_cutoff_ts
        )
        cardio = self._repo.list_cardio(
            request.athlete_id, request.as_of_date, request.input_cutoff_ts
        )
        context_events = self._repo.list_context_events(
            request.athlete_id, request.as_of_date, request.input_cutoff_ts
        )
        reds_tuple = self._repo.get_latest_reds_screening(
            request.athlete_id, request.as_of_date, request.input_cutoff_ts
        )
        latest_reds = reds_tuple[0] if reds_tuple is not None else None

        # Stage 2 & 3: Data quality + 4 isolated domain evaluators
        dq, days_tracked, completed_sessions = _compute_data_quality(
            request.as_of_date, bodyweights, nutrition, sessions
        )

        strength_state = evaluate_strength_domain_state(
            as_of_date=request.as_of_date,
            sessions=sessions,
            bodyweights=bodyweights,
            cardio_sessions=cardio,
            anchor_configs=request.anchor_configs,
            planned_weekly_frequency=profile.weekly_frequency,
            fallback_bodyweight_kg=profile.weight_kg,
            catalog=self._catalog,
            config=self._config,
            allow_missing_rir_for_novice=profile.training_experience_months < 6,
        )

        recovery_state = evaluate_recovery_domain_state(
            as_of_date=request.as_of_date,
            observations=recovery_obs,
            config=self._config,
        )

        nutrition_eval = evaluate_nutrition_domain_state(
            profile=profile,
            as_of_date=request.as_of_date,
            bodyweights=bodyweights,
            nutrition_logs=nutrition,
            context_events=context_events,
            config=self._config,
        )

        # Stage 6: Guardrails (D9 Priority #1) -> Phases 0..3 -> Decision Rules
        guardrail_res = evaluate_guardrails_and_modes(
            profile=profile,
            as_of_date=request.as_of_date,
            recovery_state=recovery_state,
            energy_state=nutrition_eval.energy_balance,
            data_quality=dq,
            config=self._config,
            days_tracked=days_tracked,
            completed_sessions=completed_sessions,
            latest_reds_screening=latest_reds,
        )
        modes = guardrail_res.operational_modes

        candidates: list[DecisionProposalDTO] = []

        # D1 starting plan if no completed sessions and not in Hard/Abstention
        if completed_sessions == 0 and modes.training_mode not in {
            TrainingOperationalMode.HARD_ABSTENTION,
            TrainingOperationalMode.ABSTENTION,
        }:
            _, d1_prop = evaluate_d1_starting_plan(
                profile, request.as_of_date, self._catalog, self._config
            )
            candidates.append(d1_prop)

        # D6 reactive deload & D5 plateau detector
        if modes.training_mode not in {
            TrainingOperationalMode.HARD_ABSTENTION,
            TrainingOperationalMode.ABSTENTION,
            TrainingOperationalMode.COLD_START,
        }:
            d6_prop = evaluate_d6_reactive_deload(
                request.athlete_id,
                request.as_of_date,
                strength_state,
                recovery_state,
                self._config,
                pain_deload_required=guardrail_res.deload_required_by_pain,
            )
            if d6_prop is not None:
                candidates.append(d6_prop)
            else:
                vol_map = dict(strength_state.weekly_muscle_volume)
                for anchor in strength_state.anchors:
                    ex_def = self._catalog.get(anchor.exercise_code)
                    primary_muscle = ex_def.muscle_weights[0][0] if ex_def and ex_def.muscle_weights else "general"
                    d5_prop = evaluate_d5_plateau_detector(
                        profile=profile,
                        as_of_date=request.as_of_date,
                        anchor=anchor,
                        muscle_group=primary_muscle,
                        current_weekly_sets=vol_map.get(primary_muscle, 0.0),
                        current_session_sets=min(vol_map.get(primary_muscle, 0.0), 8.0),
                        recovery_state=recovery_state,
                        session_adherence_14d=strength_state.session_adherence_14d,
                        days_since_last_workout=dq.days_since_last_workout,
                        config=self._config,
                    )
                    if d5_prop is not None:
                        candidates.append(d5_prop)

        # D8 14-day nutrition adjustment (if current targets provided)
        if (
            request.current_calorie_target_kcal is not None
            and request.current_protein_target_g is not None
            and modes.nutrition_mode == NutritionOperationalMode.ACTIVE_ADAPTIVE
        ):
            d8_prop = evaluate_d8_nutrition_adjustment(
                profile=profile,
                as_of_date=request.as_of_date,
                nutrition_eval=nutrition_eval,
                nutrition_mode=modes.nutrition_mode,
                current_calorie_target_kcal=request.current_calorie_target_kcal,
                current_protein_target_g=request.current_protein_target_g,
                current_fat_target_g=request.current_fat_target_g,
                config=self._config,
            )
            if d8_prop is not None:
                candidates.append(d8_prop)

        # Apply Priority #1 D9 vetos
        final_proposals_raw = apply_guardrail_vetos(candidates, guardrail_res)

        # Stage 7: Enforce causal_lint before audit persistence (NFR-008)
        audited_proposals: list[DecisionProposalDTO] = []
        for prop in final_proposals_raw:
            audited, lint_res = audit_proposal_causal_hygiene(prop)
            if not lint_res.passed:
                raise RuntimeError(
                    f"Causal lint failed for {prop.rule_id.value}/{prop.action_code}: "
                    f"{lint_res.matched_forbidden_phrases}"
                )
            audited_proposals.append(audited)

        # Stage 4/7 Persistence: calculation_runs + computed states + recommendations_audit
        run_id = uuid4()
        self._repo.save_calculation_run(
            run_id=run_id,
            athlete_id=request.athlete_id,
            as_of_date=request.as_of_date,
            input_cutoff_ts=request.input_cutoff_ts,
            algo_version_set_json=self._config.to_json(),
            is_replay=request.is_replay,
            created_at=self._clock.now_utc(),
        )
        self._repo.save_computed_states_and_proposals(
            run_id=run_id,
            athlete_id=request.athlete_id,
            as_of_date=request.as_of_date,
            strength_state=strength_state,
            energy_state=nutrition_eval.energy_balance,
            recovery_state=recovery_state,
            modes=modes,
            proposals=audited_proposals,
        )

        digest = _compute_deterministic_digest(
            as_of_date=request.as_of_date,
            algo_semver=self._config.semver,
            strength_state=strength_state,
            energy_state=nutrition_eval.energy_balance,
            recovery_state=recovery_state,
            modes=modes,
            proposals=audited_proposals,
        )

        return PipelineResult(
            run_id=run_id,
            athlete_id=request.athlete_id,
            as_of_date=request.as_of_date,
            input_cutoff_ts=request.input_cutoff_ts,
            is_replay=request.is_replay,
            algo_semver=self._config.semver,
            strength_state=strength_state,
            recovery_state=recovery_state,
            nutrition_eval=nutrition_eval,
            data_quality=dq,
            operational_modes=modes,
            proposals=tuple(audited_proposals),
            digest_sha256=digest,
        )

    def run_replay(
        self,
        athlete_id: UUID,
        as_of_date: date,
        input_cutoff_ts: datetime,
        anchor_configs: tuple[AnchorSeriesConfig, ...] = (),
        current_calorie_target_kcal: float | None = None,
        current_protein_target_g: float | None = None,
        current_fat_target_g: float | None = None,
    ) -> PipelineResult:
        """Run deterministic Replay (is_replay=True) without mutating production audit rows."""
        return self.run(
            PipelineRequest(
                athlete_id=athlete_id,
                as_of_date=as_of_date,
                input_cutoff_ts=input_cutoff_ts,
                is_replay=True,
                anchor_configs=anchor_configs,
                current_calorie_target_kcal=current_calorie_target_kcal,
                current_protein_target_g=current_protein_target_g,
                current_fat_target_g=current_fat_target_g,
            )
        )
