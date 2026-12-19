"""Canonical exercise catalog package (T-02.3)."""

from engine.domain.catalog.registry import (
    VALID_MUSCLE_ALPHAS,
    ExerciseCatalog,
    ExerciseDefinition,
    KBwEvidenceStatus,
    load_canonical_catalog,
    normalize_exercise_name,
)

__all__ = [
    "ExerciseCatalog",
    "ExerciseDefinition",
    "KBwEvidenceStatus",
    "VALID_MUSCLE_ALPHAS",
    "load_canonical_catalog",
    "normalize_exercise_name",
]
