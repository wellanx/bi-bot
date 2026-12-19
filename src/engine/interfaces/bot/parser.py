"""Deterministic Russian/English workout, nutrition, and bodyweight parser (T-08.3).

Covers FR-002, NFR-007, TR-03, AQ-002. Zero LLM dependencies: fast, predictable,
and validated directly against the canonical ExerciseCatalog.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from engine.domain.catalog import ExerciseCatalog, load_canonical_catalog


@dataclass(frozen=True, slots=True)
class ParsedBodyweight:
    weight_kg: float


@dataclass(frozen=True, slots=True)
class ParsedNutrition:
    calories_kcal: float
    protein_g: float
    fat_g: float | None = None
    carbs_g: float | None = None


@dataclass(frozen=True, slots=True)
class ParsedWorkoutSet:
    exercise_code: str
    exercise_name_ru: str
    weight_kg: float
    reps: int
    sets_count: int
    rir: float | None


ParsedMessage = ParsedBodyweight | ParsedNutrition | ParsedWorkoutSet

_BW_RE = re.compile(r"^(?:вес\s+)?(\d{2,3}(?:[.,]\d{1,2})?)(?:\s*кг)?$", re.IGNORECASE)
_NUTR_RE = re.compile(
    r"^(?:(?:еда|питание|кбжу)\s+)?(\d{3,4})\s+(\d{2,3})(?:\s+(\d{1,3})\s+(\d{1,4}))?$",
    re.IGNORECASE,
)
# Matches e.g.:
# "жим 100х5х3 RIR 2", "жим лежа 97.5x5 rir 1.5", "подтягивания 15х6х3", "присед 120 5"
_WORKOUT_RE = re.compile(
    r"^(?P<name>[а-яёa-z0-9\s\-+()]+?)\s+"
    r"(?P<weight>\d+(?:[.,]\d+)?)\s*"
    r"(?:[xх*×]\s*|\s+)"
    r"(?P<reps>\d{1,2})"
    r"(?:\s*[xх*×]\s*(?P<sets>\d{1,2}))?"
    r"(?:\s*(?:rir|рир)\s*[:=]?\s*(?P<rir>\d+(?:[.,]\d+)?))?$",
    re.IGNORECASE,
)


def _to_float(raw: str) -> float:
    return float(raw.replace(",", "."))


def parse_user_message(
    text: str,
    catalog: ExerciseCatalog | None = None,
    user_synonyms: Mapping[str, str] | None = None,
) -> ParsedMessage | None:
    """Parse a short user log message deterministically into a structured observation."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None

    # 1. Bodyweight: "81.4" or "вес 81,4 кг"
    bw_m = _BW_RE.match(cleaned)
    if bw_m:
        val = _to_float(bw_m.group(1))
        if 30.0 <= val <= 250.0:
            return ParsedBodyweight(weight_kg=round(val, 2))

    # 2. Nutrition: "2250 170" or "2250 170 65 230" or "еда 2250 170 65 230"
    nutr_m = _NUTR_RE.match(cleaned)
    if nutr_m:
        kcal = float(nutr_m.group(1))
        prot = float(nutr_m.group(2))
        fat = float(nutr_m.group(3)) if nutr_m.group(3) else None
        carbs = float(nutr_m.group(4)) if nutr_m.group(4) else None
        if 500.0 <= kcal <= 10000.0 and 10.0 <= prot <= 500.0:
            return ParsedNutrition(
                calories_kcal=kcal,
                protein_g=prot,
                fat_g=fat,
                carbs_g=carbs,
            )

    # 3. Workout sets: "жим 100х5х3 RIR 2"
    w_m = _WORKOUT_RE.match(cleaned)
    if w_m:
        cat = catalog or load_canonical_catalog()
        raw_name = w_m.group("name").strip()
        ex_def = cat.resolve(raw_name, user_synonyms=user_synonyms)
        if ex_def is not None:
            weight = _to_float(w_m.group("weight"))
            reps = int(w_m.group("reps"))
            sets_count = int(w_m.group("sets")) if w_m.group("sets") else 1
            rir = _to_float(w_m.group("rir")) if w_m.group("rir") else None
            if 0.0 <= weight <= 500.0 and 1 <= reps <= 50 and 1 <= sets_count <= 20:
                return ParsedWorkoutSet(
                    exercise_code=ex_def.code,
                    exercise_name_ru=ex_def.display_name_ru.lower(),
                    weight_kg=round(weight, 2),
                    reps=reps,
                    sets_count=sets_count,
                    rir=rir,
                )

    return None
