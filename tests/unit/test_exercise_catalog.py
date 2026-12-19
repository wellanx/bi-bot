"""Unit tests for canonical exercise catalog and synonym resolution (T-02.3)."""

from __future__ import annotations

import unittest

from engine.domain.catalog import (
    VALID_MUSCLE_ALPHAS,
    ExerciseDefinition,
    KBwEvidenceStatus,
    load_canonical_catalog,
)
from tests.markers import pytest


class TestExerciseCatalog(unittest.TestCase):
    @pytest.mark.req("FR-002", "BR-005")
    def test_canonical_catalog_loads_and_enforces_alpha_and_kbw_invariants(self) -> None:
        catalog = load_canonical_catalog()
        self.assertEqual(catalog.version, "1.0.0")
        exercises = catalog.all_exercises()
        self.assertGreaterEqual(len(exercises), 15)

        for ex in exercises:
            for _, alpha in ex.muscle_weights:
                self.assertIn(alpha, VALID_MUSCLE_ALPHAS)
            self.assertGreaterEqual(ex.k_bw, 0.0)
            self.assertLessEqual(ex.k_bw, 1.0)

        # Streetlifting approximations must be explicitly marked (DEC-02)
        pull_up = catalog.get("weighted_pull_up")
        self.assertIsNotNone(pull_up)
        assert pull_up is not None
        self.assertTrue(pull_up.uses_k_bw_approximation)
        self.assertAlmostEqual(pull_up.k_bw, 0.95)

        # Push-up k_bw is force-plate verified
        push_up = catalog.get("push_up")
        self.assertIsNotNone(push_up)
        assert push_up is not None
        self.assertFalse(push_up.uses_k_bw_approximation)
        self.assertEqual(push_up.k_bw_evidence_status, KBwEvidenceStatus.FORCE_PLATE_VERIFIED)

        # Biarticular isolation exercises exist for hypertrophy coverage (BR-005)
        self.assertGreaterEqual(len(catalog.biarticular_isolations()), 4)

    @pytest.mark.req("FR-002")
    def test_synonym_resolution_canonical_and_user_aliases(self) -> None:
        catalog = load_canonical_catalog()

        # Yo/Ye normalization in Russian
        self.assertEqual(catalog.resolve("Жим лёжа").code, "barbell_bench_press")  # type: ignore[union-attr]
        self.assertEqual(catalog.resolve("жим лежа").code, "barbell_bench_press")  # type: ignore[union-attr]
        self.assertEqual(catalog.resolve("брусья").code, "weighted_dip")  # type: ignore[union-attr]

        # User synonyms map to canonical code without altering alpha
        resolved = catalog.resolve("мой жим", user_synonyms={"Мой жим": "barbell_bench_press"})
        self.assertIsNotNone(resolved)
        assert resolved is not None
        self.assertEqual(resolved.code, "barbell_bench_press")
        self.assertEqual(resolved.muscle_weights_dict()["pectorals"], 1.0)

        with self.assertRaises(ValueError):
            catalog.resolve("bad_alias", user_synonyms={"bad_alias": "nonexistent_code"})

    @pytest.mark.req("BR-005")
    def test_invalid_alpha_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ExerciseDefinition(
                code="invalid_ex",
                display_name_ru="Тест",
                display_name_en="Test",
                movement_pattern="isolation",
                body_region="upper",
                is_anchor_eligible=False,
                is_biarticular_isolation=False,
                k_bw=0.0,
                k_bw_evidence_status=KBwEvidenceStatus.NOT_APPLICABLE,
                muscle_weights=(("biceps", 0.75),),  # forbidden alpha
                synonyms=(),
            )


if __name__ == "__main__":
    unittest.main()
