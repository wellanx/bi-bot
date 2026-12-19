"""ALG-001: Effective weight, warmup filter, fractional volume, sRPE-TL, and >4 MAD outlier detection.

Covers FR-002, ALG-001, BR-003, BR-005, NFR-004, SC-09, SC-11, SC-24.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from engine.domain.catalog import ExerciseCatalog, ExerciseDefinition
from engine.domain.config import AlgorithmVersionSet
from engine.domain.models.observations import QCStatus, WorkoutSetObs

MAD_NORMAL_CONSISTENCY = 1.4826


@dataclass(frozen=True, slots=True)
class OutlierCheckResult:
    """Result of robust >4 MAD outlier check (FR-002, BR-003)."""

    is_outlier: bool
    median: float | None
    mad: float | None
    modified_z: float | None
    recommended_qc_status: QCStatus


def calculate_effective_weight(
    external_weight_kg: float,
    bodyweight_kg: float,
    k_bw: float,
) -> float:
    """Compute effective load W_eff = k_bw * BW + W_ext (ALG-001, SC-24)."""
    if external_weight_kg < 0.0:
        raise ValueError("external_weight_kg must be >= 0")
    if bodyweight_kg <= 0.0:
        raise ValueError("bodyweight_kg must be > 0")
    if not (0.0 <= k_bw <= 1.0):
        raise ValueError("k_bw must be in [0.0, 1.0]")
    return k_bw * bodyweight_kg + external_weight_kg


def is_effective_set(
    workout_set: WorkoutSetObs,
    config: AlgorithmVersionSet,
    relative_intensity: float | None = None,
    allow_missing_rir_for_novice: bool = False,
) -> bool:
    """Return True if set counts as a working (non-warmup) set (ALG-001, SC-11).

    Criterion: (RIR <= effective_rir_max) OR (I_rel >= effective_rel_intensity_min).
    Quarantined or rejected sets are never counted as effective.
    """
    if workout_set.qc_status in {QCStatus.QUARANTINED_OUTLIER, QCStatus.REJECTED}:
        return False

    rir_max = config.val("alg001.effective_rir_max")
    rel_min = config.val("alg001.effective_rel_intensity_min")

    by_rir = workout_set.rir is not None and workout_set.rir <= rir_max
    by_intensity = relative_intensity is not None and relative_intensity >= rel_min
    if by_rir or by_intensity:
        return True
    if workout_set.rir is None and relative_intensity is None and allow_missing_rir_for_novice:
        return True
    return False


def calculate_fractional_volume(
    sets: Iterable[WorkoutSetObs],
    catalog: ExerciseCatalog,
    config: AlgorithmVersionSet,
    relative_intensities: dict[str, float] | None = None,
    allow_missing_rir_for_novice: bool = False,
) -> dict[str, float]:
    """Compute fractional muscle volume V_{m,w} = sum(I_eff(s) * alpha_{e,m}) (ALG-001, BR-005)."""
    volume: dict[str, float] = {}
    rel_map = relative_intensities or {}

    for s in sets:
        ex: ExerciseDefinition | None = catalog.get(s.exercise_code)
        if ex is None:
            raise KeyError(f"Unknown canonical exercise_code: {s.exercise_code!r}")
        rel_i = rel_map.get(str(s.set_id))
        if not is_effective_set(
            workout_set=s,
            config=config,
            relative_intensity=rel_i,
            allow_missing_rir_for_novice=allow_missing_rir_for_novice,
        ):
            continue
        for muscle, alpha in ex.muscle_weights:
            volume[muscle] = round(volume.get(muscle, 0.0) + alpha, 4)

    return volume


def calculate_srpe_tl(srpe: float, duration_min: float) -> float:
    """Compute session RPE training load sRPE-TL = sRPE * duration_min (ALG-001)."""
    if not (0.0 <= srpe <= 10.0):
        raise ValueError(f"srpe must be in [0, 10], got {srpe}")
    if duration_min <= 0.0:
        raise ValueError(f"duration_min must be > 0, got {duration_min}")
    return srpe * duration_min


def detect_mad_outlier(
    value: float,
    history: Sequence[float],
    config: AlgorithmVersionSet,
    min_history: int = 4,
    zero_mad_epsilon: float = 1e-6,
) -> OutlierCheckResult:
    """Detect >4 MAD outlier without NaN even when MAD == 0 (FR-002, BR-003, NFR-004, SC-09)."""
    if not math.isfinite(value):
        raise ValueError(f"value must be finite, got {value!r}")

    clean_history = [float(x) for x in history if math.isfinite(x)]
    if len(clean_history) < min_history:
        return OutlierCheckResult(
            is_outlier=False,
            median=None,
            mad=None,
            modified_z=None,
            recommended_qc_status=QCStatus.VALID,
        )

    med = float(statistics.median(clean_history))
    abs_devs = [abs(x - med) for x in clean_history]
    mad = float(statistics.median(abs_devs))
    threshold = config.val("alg001.outlier_mad_threshold")

    diff = abs(value - med)
    if mad == 0.0:
        # When history is constant (MAD == 0), flag only if deviation exceeds relative floor
        # (5% of |median| or zero_mad_epsilon) to avoid false alarms or division by zero.
        rel_floor = max(abs(med) * 0.05, zero_mad_epsilon)
        if diff <= rel_floor:
            return OutlierCheckResult(
                is_outlier=False,
                median=med,
                mad=0.0,
                modified_z=0.0,
                recommended_qc_status=QCStatus.VALID,
            )
        z_est = diff / rel_floor
        is_out = z_est > threshold
        return OutlierCheckResult(
            is_outlier=is_out,
            median=med,
            mad=0.0,
            modified_z=z_est,
            recommended_qc_status=QCStatus.QUARANTINED_OUTLIER if is_out else QCStatus.VALID,
        )

    mod_z = diff / (MAD_NORMAL_CONSISTENCY * mad)
    is_out = mod_z > threshold
    return OutlierCheckResult(
        is_outlier=is_out,
        median=med,
        mad=mad,
        modified_z=mod_z,
        recommended_qc_status=QCStatus.QUARANTINED_OUTLIER if is_out else QCStatus.VALID,
    )
