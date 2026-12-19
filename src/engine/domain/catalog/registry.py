"""Canonical exercise catalog with fractional muscle weights and k_bw metadata (T-02.3).

Covers FR-002, BR-005, AQ-001, OQ-001.
Canonical alpha_{e,m} in {0.5, 1.0} and k_bw are immutable; users may only attach
custom synonym mappings pointing to canonical exercise codes.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

VALID_MUSCLE_ALPHAS: frozenset[float] = frozenset({0.5, 1.0})


class KBwEvidenceStatus(StrEnum):
    NOT_APPLICABLE = "not_applicable"
    FORCE_PLATE_VERIFIED = "force_plate_verified"
    BIOMECHANICAL_APPROXIMATION = "biomechanical_approximation"


def normalize_exercise_name(raw_name: str) -> str:
    """Normalize exercise names/synonyms for deterministic lookup."""
    return " ".join(raw_name.strip().lower().replace("ё", "е").split())


@dataclass(frozen=True, slots=True)
class ExerciseDefinition:
    """Immutable canonical exercise definition."""

    code: str
    display_name_ru: str
    display_name_en: str
    movement_pattern: str
    body_region: str
    is_anchor_eligible: bool
    is_biarticular_isolation: bool
    k_bw: float
    k_bw_evidence_status: KBwEvidenceStatus
    muscle_weights: tuple[tuple[str, float], ...]
    synonyms: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.code.strip():
            raise ValueError("exercise code must be non-empty")
        if self.body_region not in {"upper", "lower"}:
            raise ValueError(f"body_region must be 'upper' or 'lower', got {self.body_region!r}")
        if not (0.0 <= self.k_bw <= 1.0):
            raise ValueError(f"k_bw must be in [0.0, 1.0], got {self.k_bw}")
        if not self.muscle_weights:
            raise ValueError(f"exercise {self.code!r} must define at least one muscle weight")
        for muscle, alpha in self.muscle_weights:
            if not muscle.strip():
                raise ValueError("muscle name must be non-empty")
            if alpha not in VALID_MUSCLE_ALPHAS:
                raise ValueError(
                    f"alpha for ({self.code}, {muscle}) must be in {{0.5, 1.0}}, got {alpha}"
                )

    @property
    def uses_k_bw_approximation(self) -> bool:
        """True when k_bw is a biomechanical approximation (e.g. pull-ups/dips, DEC-02)."""
        return self.k_bw_evidence_status == KBwEvidenceStatus.BIOMECHANICAL_APPROXIMATION

    def muscle_weights_dict(self) -> dict[str, float]:
        return dict(self.muscle_weights)


class ExerciseCatalog:
    """Read-only canonical exercise registry with optional user synonym resolution."""

    def __init__(self, version: str, exercises: tuple[ExerciseDefinition, ...]) -> None:
        self._version = version
        by_code: dict[str, ExerciseDefinition] = {}
        by_synonym: dict[str, str] = {}

        for ex in exercises:
            if ex.code in by_code:
                raise ValueError(f"Duplicate canonical exercise code: {ex.code!r}")
            by_code[ex.code] = ex

            candidate_keys = (
                ex.code,
                ex.display_name_ru,
                ex.display_name_en,
                *ex.synonyms,
            )
            for key in candidate_keys:
                norm = normalize_exercise_name(key)
                if norm in by_synonym and by_synonym[norm] != ex.code:
                    raise ValueError(
                        f"Ambiguous synonym {key!r} mapped to both "
                        f"{by_synonym[norm]!r} and {ex.code!r}"
                    )
                by_synonym[norm] = ex.code

        self._by_code = by_code
        self._by_synonym = by_synonym

    @property
    def version(self) -> str:
        return self._version

    def get(self, code: str) -> ExerciseDefinition | None:
        return self._by_code.get(code)

    def all_exercises(self) -> tuple[ExerciseDefinition, ...]:
        return tuple(self._by_code.values())

    def anchor_exercises(self) -> tuple[ExerciseDefinition, ...]:
        return tuple(ex for ex in self._by_code.values() if ex.is_anchor_eligible)

    def biarticular_isolations(self) -> tuple[ExerciseDefinition, ...]:
        return tuple(ex for ex in self._by_code.values() if ex.is_biarticular_isolation)

    def resolve(
        self,
        query: str,
        user_synonyms: Mapping[str, str] | None = None,
    ) -> ExerciseDefinition | None:
        """Resolve an exercise name via user synonyms first, then canonical registry."""
        norm = normalize_exercise_name(query)
        if not norm:
            return None
        if user_synonyms:
            normalized_user_map = {
                normalize_exercise_name(alias): target_code
                for alias, target_code in user_synonyms.items()
            }
            if norm in normalized_user_map:
                target_code = normalized_user_map[norm]
                if target_code not in self._by_code:
                    raise ValueError(
                        f"User synonym {query!r} points to unknown canonical code {target_code!r}"
                    )
                return self._by_code[target_code]
        code = self._by_synonym.get(norm)
        return self._by_code.get(code) if code is not None else None


def load_canonical_catalog(path: Path | None = None) -> ExerciseCatalog:
    """Load the versioned canonical JSON exercise catalog."""
    catalog_path = path or (Path(__file__).resolve().parent / "exercises_v1.json")
    raw = json.loads(catalog_path.read_text(encoding="utf-8"))
    exercises = tuple(
        ExerciseDefinition(
            code=item["code"],
            display_name_ru=item["display_name_ru"],
            display_name_en=item["display_name_en"],
            movement_pattern=item["movement_pattern"],
            body_region=item["body_region"],
            is_anchor_eligible=bool(item["is_anchor_eligible"]),
            is_biarticular_isolation=bool(item["is_biarticular_isolation"]),
            k_bw=float(item["k_bw"]),
            k_bw_evidence_status=KBwEvidenceStatus(item["k_bw_evidence_status"]),
            muscle_weights=tuple(
                (str(muscle), float(alpha)) for muscle, alpha in item["muscle_weights"].items()
            ),
            synonyms=tuple(str(s) for s in item.get("synonyms", ())),
        )
        for item in raw["exercises"]
    )
    return ExerciseCatalog(version=str(raw["catalog_version"]), exercises=exercises)
