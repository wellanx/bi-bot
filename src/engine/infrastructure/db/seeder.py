"""Idempotent seeder for canonical exercise catalog and algorithm_versions v1.0.0 (T-07.1).

Covers FR-002, BR-005, ADR-003.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from engine.domain.catalog import ExerciseCatalog, load_canonical_catalog
from engine.domain.config import AlgorithmVersionSet, build_default_v1_0_0


@dataclass(frozen=True, slots=True)
class SeedReport:
    """Counts of seeded reference records."""

    exercises_upserted: int
    muscle_weights_upserted: int
    algorithm_versions_upserted: int


def seed_catalog_and_versions_dbapi(
    conn: sqlite3.Connection,
    catalog: ExerciseCatalog | None = None,
    algo_version: AlgorithmVersionSet | None = None,
    seeded_at: datetime | None = None,
) -> SeedReport:
    """Idempotently seed exercises, exercise_muscle_weights, and algorithm_versions via DB-API."""
    cat = catalog or load_canonical_catalog()
    ver = algo_version or build_default_v1_0_0()
    ts = (seeded_at or datetime(2026, 1, 1, 0, 0, tzinfo=UTC)).isoformat()

    exercises_count = 0
    weights_count = 0

    conn.execute("PRAGMA foreign_keys = ON;")
    for ex in cat.all_exercises():
        conn.execute(
            """
            INSERT INTO exercises (
                exercise_code, display_name_ru, display_name_en, movement_pattern,
                is_anchor_eligible, k_bw, k_bw_evidence_status, synonyms_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(exercise_code) DO UPDATE SET
                display_name_ru = excluded.display_name_ru,
                display_name_en = excluded.display_name_en,
                movement_pattern = excluded.movement_pattern,
                is_anchor_eligible = excluded.is_anchor_eligible,
                k_bw = excluded.k_bw,
                k_bw_evidence_status = excluded.k_bw_evidence_status,
                synonyms_json = excluded.synonyms_json
            """,
            (
                ex.exercise_code,
                ex.display_name_ru,
                ex.display_name_en,
                ex.movement_pattern,
                1 if ex.is_anchor_eligible else 0,
                ex.k_bw,
                ex.k_bw_evidence_status.value,
                json.dumps(list(ex.synonyms), ensure_ascii=False),
            ),
        )
        exercises_count += 1

        for muscle_group, alpha in ex.muscle_weights:
            conn.execute(
                """
                INSERT INTO exercise_muscle_weights (exercise_code, muscle_group, weight_alpha)
                VALUES (?, ?, ?)
                ON CONFLICT(exercise_code, muscle_group) DO UPDATE SET
                    weight_alpha = excluded.weight_alpha
                """,
                (ex.exercise_code, muscle_group, float(alpha)),
            )
            weights_count += 1

    conn.execute(
        """
        INSERT INTO algorithm_versions (
            semver, params_json, evidence_status, sha256_digest, created_at
        )
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(semver) DO UPDATE SET
            params_json = excluded.params_json,
            evidence_status = excluded.evidence_status,
            sha256_digest = excluded.sha256_digest
        """,
        (
            ver.semver,
            ver.to_json(),
            "mixed",
            ver.digest_sha256(),
            ts,
        ),
    )
    conn.commit()
    return SeedReport(
        exercises_upserted=exercises_count,
        muscle_weights_upserted=weights_count,
        algorithm_versions_upserted=1,
    )
