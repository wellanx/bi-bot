"""Versioned AlgorithmVersionSet v1.0.0 with scientific_fact / heuristic tags (T-02.4).

Covers ADR-003, TR-07, OQ-002, OQ-006.
All numeric thresholds and model hyperparameters live here rather than inline in algorithms.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class EvidenceStatus(StrEnum):
    SCIENTIFIC_FACT = "scientific_fact"
    HEURISTIC = "heuristic"


@dataclass(frozen=True, slots=True)
class AlgorithmParameter:
    """Single versioned numeric parameter with provenance tag."""

    key: str
    value: float | int
    evidence_status: EvidenceStatus
    source_ref: str

    def __post_init__(self) -> None:
        if not self.key.strip():
            raise ValueError("parameter key must be non-empty")
        if not self.source_ref.strip():
            raise ValueError("source_ref must be non-empty")


@dataclass(frozen=True, slots=True)
class AlgorithmVersionSet:
    """Immutable, serializable versioned parameter registry for the analytical engine."""

    semver: str
    parameters: tuple[AlgorithmParameter, ...]

    def __post_init__(self) -> None:
        if not self.semver.strip():
            raise ValueError("semver must be non-empty")
        keys = [p.key for p in self.parameters]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate parameter keys in AlgorithmVersionSet")

    def get(self, key: str) -> AlgorithmParameter:
        for p in self.parameters:
            if p.key == key:
                return p
        raise KeyError(f"Unknown algorithm parameter: {key!r}")

    def val(self, key: str) -> float:
        return float(self.get(key).value)

    def intval(self, key: str) -> int:
        return int(self.get(key).value)

    def by_evidence(self, status: EvidenceStatus) -> tuple[AlgorithmParameter, ...]:
        return tuple(p for p in self.parameters if p.evidence_status == status)

    def to_params_dict(self) -> dict[str, dict[str, Any]]:
        return {
            p.key: {
                "value": p.value,
                "evidence_status": p.evidence_status.value,
                "source_ref": p.source_ref,
            }
            for p in self.parameters
        }

    def to_params_json(self) -> str:
        return json.dumps(self.to_params_dict(), sort_keys=True, ensure_ascii=False)

    def config_digest(self) -> str:
        payload = f"{self.semver}:{self.to_params_json()}".encode()
        return hashlib.sha256(payload).hexdigest()


def build_default_v1_0_0() -> AlgorithmVersionSet:
    """Construct canonical MVP v1.0.0 parameter set from SRS ALG-001..ALG-008 & BR-001..BR-010."""
    params: tuple[AlgorithmParameter, ...] = (
        # ALG-001: Training load, warmup filter, volume & outlier quarantine
        AlgorithmParameter("alg001.effective_rir_max", 4.0, EvidenceStatus.HEURISTIC, "ALG-001"),
        AlgorithmParameter("alg001.effective_rel_intensity_min", 0.65, EvidenceStatus.SCIENTIFIC_FACT, "ALG-001"),
        AlgorithmParameter("alg001.outlier_mad_threshold", 4.0, EvidenceStatus.HEURISTIC, "FR-002 / BR-003"),
        AlgorithmParameter("alg001.session_volume_limit_sets", 11.0, EvidenceStatus.SCIENTIFIC_FACT, "BR-005 / Sports Med 2026"),
        AlgorithmParameter("alg001.weekly_volume_autotitration_cap", 20.0, EvidenceStatus.HEURISTIC, "BR-005"),
        AlgorithmParameter("alg001.cardio_lower_separation_hours", 3.0, EvidenceStatus.SCIENTIFIC_FACT, "BR-005 / Schumann 2022"),
        # ALG-002: Piecewise e1RM +/- sigma
        AlgorithmParameter("alg002.e1rm_min_reps", 1, EvidenceStatus.SCIENTIFIC_FACT, "BR-004 / Nuzzo 2024"),
        AlgorithmParameter("alg002.e1rm_max_reps", 10, EvidenceStatus.SCIENTIFIC_FACT, "BR-004 / Nuzzo 2024"),
        AlgorithmParameter("alg002.e1rm_max_rir", 3.0, EvidenceStatus.SCIENTIFIC_FACT, "BR-004 / Halperin 2022"),
        AlgorithmParameter("alg002.e1rm_max_rtot", 12.0, EvidenceStatus.SCIENTIFIC_FACT, "ALG-002"),
        AlgorithmParameter("alg002.sigma_rir_non_failure", 1.45, EvidenceStatus.SCIENTIFIC_FACT, "ALG-002 / Halperin 2022"),
        AlgorithmParameter("alg002.sigma_rir_failure", 0.25, EvidenceStatus.HEURISTIC, "ALG-002"),
        AlgorithmParameter("alg002.sigma_eq_per_rep_above_1", 0.02, EvidenceStatus.HEURISTIC, "ALG-002"),
        AlgorithmParameter("alg002.swc_strength_pct", 0.02, EvidenceStatus.HEURISTIC, "ALG-002 / Swinton 2018"),
        AlgorithmParameter("alg002.swc_secondary_pct", 0.03, EvidenceStatus.HEURISTIC, "ALG-002 / Swinton 2018"),
        AlgorithmParameter("alg002.te_multiplier", 1.5, EvidenceStatus.HEURISTIC, "ALG-002"),
        # ALG-003: Weight & volume autoregulation
        AlgorithmParameter("alg003.dp_upper_step_pct", 0.025, EvidenceStatus.HEURISTIC, "ALG-003"),
        AlgorithmParameter("alg003.dp_lower_step_pct", 0.035, EvidenceStatus.HEURISTIC, "ALG-003"),
        AlgorithmParameter("alg003.rir_shift_step_pct", 0.03, EvidenceStatus.HEURISTIC, "ALG-003"),
        AlgorithmParameter("alg003.max_session_load_shift_pct", 0.05, EvidenceStatus.HEURISTIC, "FR-009 / ALG-003"),
        AlgorithmParameter("alg003.missed_rep_penalty_pct", 0.04, EvidenceStatus.HEURISTIC, "ALG-003"),
        AlgorithmParameter("alg003.missed_rep_max_drop_pct", 0.10, EvidenceStatus.HEURISTIC, "OQ-006 / ALG-003"),
        AlgorithmParameter("alg003.doms_reduction_threshold", 6.0, EvidenceStatus.HEURISTIC, "FR-010 / ALG-003"),
        AlgorithmParameter("alg003.doms_volume_reduction_pct", 0.25, EvidenceStatus.HEURISTIC, "FR-010 / ALG-003"),
        # ALG-004: Independent recovery channels (MAA) & shrinkage kappa_j
        AlgorithmParameter("alg004.kappa_recovery", 21.0, EvidenceStatus.HEURISTIC, "ALG-004 / Hecksteden 2017"),
        AlgorithmParameter("alg004.kappa_strength", 14.0, EvidenceStatus.HEURISTIC, "OQ-002"),
        AlgorithmParameter("alg004.kappa_nutrition", 21.0, EvidenceStatus.HEURISTIC, "OQ-002"),
        AlgorithmParameter("alg004.epsilon_sleep_hours", 0.5, EvidenceStatus.HEURISTIC, "ALG-004"),
        AlgorithmParameter("alg004.epsilon_rhr_bpm", 2.0, EvidenceStatus.HEURISTIC, "ALG-004"),
        AlgorithmParameter("alg004.epsilon_ln_rmssd", 0.05, EvidenceStatus.HEURISTIC, "ALG-004"),
        AlgorithmParameter("alg004.epsilon_subjective_1_5", 0.35, EvidenceStatus.HEURISTIC, "ALG-004"),
        AlgorithmParameter("alg004.zone_yellow_z", 1.2, EvidenceStatus.HEURISTIC, "ALG-004"),
        AlgorithmParameter("alg004.zone_red_z", 1.75, EvidenceStatus.HEURISTIC, "ALG-004"),
        AlgorithmParameter("alg004.sleep_red_hours", 5.5, EvidenceStatus.SCIENTIFIC_FACT, "ALG-004 / Craven 2022"),
        AlgorithmParameter("alg004.sleep_acute_warning_hours", 6.0, EvidenceStatus.SCIENTIFIC_FACT, "DT-001 / Craven 2022"),
        AlgorithmParameter("alg004.joint_pain_red_threshold", 5.0, EvidenceStatus.HEURISTIC, "BR-001 / BR-006"),
        # ALG-005: CUSUM & PELT
        AlgorithmParameter("alg005.cusum_k", 0.5, EvidenceStatus.HEURISTIC, "ALG-005"),
        AlgorithmParameter("alg005.cusum_h", 3.5, EvidenceStatus.HEURISTIC, "ALG-005 / DT-002"),
        AlgorithmParameter("alg005.pelt_bic_multiplier", 2.0, EvidenceStatus.SCIENTIFIC_FACT, "ALG-005 / Killick 2012"),
        # ALG-006: Robust 2-state Kalman Filter (MVP)
        AlgorithmParameter("alg006.rho_eff_mvp_kcal_per_kg", 7700.0, EvidenceStatus.HEURISTIC, "ALG-006 MVP"),
        AlgorithmParameter("alg006.q_weight_std_kg", 0.02, EvidenceStatus.HEURISTIC, "ALG-006"),
        AlgorithmParameter("alg006.q_tdee_std_kcal", 15.0, EvidenceStatus.HEURISTIC, "ALG-006"),
        AlgorithmParameter("alg006.r0_base_std_kg", 0.55, EvidenceStatus.HEURISTIC, "ALG-006"),
        AlgorithmParameter("alg006.r0_context_std_kg", 0.85, EvidenceStatus.HEURISTIC, "ALG-006"),
        AlgorithmParameter("alg006.r0_context_days", 3, EvidenceStatus.HEURISTIC, "ALG-006"),
        AlgorithmParameter("alg006.huber_k", 2.0, EvidenceStatus.HEURISTIC, "ALG-006"),
        AlgorithmParameter("alg006.max_p_ee_variance", 250000.0, EvidenceStatus.HEURISTIC, "TR-01"),
        AlgorithmParameter("alg006.max_p_ww_variance", 25.0, EvidenceStatus.HEURISTIC, "TR-01"),
        AlgorithmParameter("alg006.carb_jump_threshold_g", 100.0, EvidenceStatus.HEURISTIC, "M4 / SC-12"),
        # BR-008 & D8: Nutrition floors and 14-day adjustment gates
        AlgorithmParameter("br008.min_rmr_multiplier", 1.1, EvidenceStatus.SCIENTIFIC_FACT, "BR-008"),
        AlgorithmParameter("br008.min_kcal_female", 1200.0, EvidenceStatus.SCIENTIFIC_FACT, "BR-008"),
        AlgorithmParameter("br008.min_kcal_male", 1500.0, EvidenceStatus.SCIENTIFIC_FACT, "BR-008"),
        AlgorithmParameter("br008.max_deficit_tdee_fraction", 0.25, EvidenceStatus.SCIENTIFIC_FACT, "BR-008"),
        AlgorithmParameter("br008.min_protein_g_per_kg", 1.6, EvidenceStatus.SCIENTIFIC_FACT, "BR-008 / Morton 2018"),
        AlgorithmParameter("br008.min_protein_deficit_g_per_kg_lbm", 2.15, EvidenceStatus.SCIENTIFIC_FACT, "BR-008"),
        AlgorithmParameter("br008.min_fat_g_per_kg", 0.65, EvidenceStatus.SCIENTIFIC_FACT, "BR-008 / Whittaker 2021"),
        AlgorithmParameter("br008.min_fat_kcal_fraction", 0.20, EvidenceStatus.SCIENTIFIC_FACT, "BR-008"),
        AlgorithmParameter("d8.min_weight_obs_14d", 8, EvidenceStatus.HEURISTIC, "DT-003"),
        AlgorithmParameter("d8.min_nutrition_obs_14d", 10, EvidenceStatus.HEURISTIC, "DT-003"),
        AlgorithmParameter("d8.max_tdee_sigma_kcal", 180.0, EvidenceStatus.HEURISTIC, "DT-003 / SC-05"),
        AlgorithmParameter("d8.max_step_fraction", 0.08, EvidenceStatus.HEURISTIC, "DT-003"),
        AlgorithmParameter("d8.min_step_fraction", 0.05, EvidenceStatus.HEURISTIC, "DT-003"),
        # BR-001 & ALG-008: Safety guardrails & confidence thresholds
        AlgorithmParameter("br001.min_age_years", 18, EvidenceStatus.SCIENTIFIC_FACT, "BR-001 / DEC-01"),
        AlgorithmParameter("br001.min_bmi", 18.5, EvidenceStatus.SCIENTIFIC_FACT, "BR-001 / WHO"),
        AlgorithmParameter("br001.min_completeness_14d", 0.50, EvidenceStatus.HEURISTIC, "BR-001 / SC-04"),
        AlgorithmParameter("br001.reds_pause_flags_min", 2, EvidenceStatus.SCIENTIFIC_FACT, "BR-001 / IOC CAT2"),
        AlgorithmParameter("alg008.high_confidence_w_min", 0.70, EvidenceStatus.HEURISTIC, "ALG-008"),
        AlgorithmParameter("alg008.moderate_confidence_w_min", 0.40, EvidenceStatus.HEURISTIC, "ALG-008"),
        AlgorithmParameter("alg008.high_confidence_completeness_min", 0.80, EvidenceStatus.HEURISTIC, "ALG-008"),
        AlgorithmParameter("alg008.high_confidence_sigma_e_max", 120.0, EvidenceStatus.HEURISTIC, "ALG-008"),
        AlgorithmParameter("alg008.moderate_confidence_sigma_e_max", 180.0, EvidenceStatus.HEURISTIC, "ALG-008"),
    )
    return AlgorithmVersionSet(semver="1.0.0", parameters=params)
