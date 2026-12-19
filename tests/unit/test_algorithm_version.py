"""Unit tests for versioned AlgorithmVersionSet v1.0.0 (T-02.4)."""

from __future__ import annotations

import json
import unittest

from engine.domain.config import (
    AlgorithmParameter,
    AlgorithmVersionSet,
    EvidenceStatus,
    build_default_v1_0_0,
)
from tests.markers import pytest


@pytest.mark.req("ADR-003")
class TestAlgorithmVersionSet(unittest.TestCase):
    def test_v1_0_0_contains_both_scientific_facts_and_heuristics(self) -> None:
        cfg = build_default_v1_0_0()
        self.assertEqual(cfg.semver, "1.0.0")
        self.assertGreater(len(cfg.by_evidence(EvidenceStatus.SCIENTIFIC_FACT)), 10)
        self.assertGreater(len(cfg.by_evidence(EvidenceStatus.HEURISTIC)), 20)

        # Verify key SRS constants are present and properly tagged
        self.assertAlmostEqual(cfg.val("alg002.sigma_rir_non_failure"), 1.45)
        self.assertEqual(
            cfg.get("alg002.sigma_rir_non_failure").evidence_status,
            EvidenceStatus.SCIENTIFIC_FACT,
        )
        self.assertAlmostEqual(cfg.val("alg005.cusum_h"), 3.5)
        self.assertEqual(cfg.get("alg005.cusum_h").evidence_status, EvidenceStatus.HEURISTIC)
        self.assertAlmostEqual(cfg.val("alg006.huber_k"), 2.0)
        self.assertAlmostEqual(cfg.val("br008.min_protein_g_per_kg"), 1.6)

    def test_serialization_and_digest_are_deterministic(self) -> None:
        c1 = build_default_v1_0_0()
        c2 = build_default_v1_0_0()
        self.assertEqual(c1.config_digest(), c2.config_digest())
        parsed = json.loads(c1.to_params_json())
        self.assertIn("alg006.rho_eff_mvp_kcal_per_kg", parsed)
        self.assertEqual(parsed["alg006.rho_eff_mvp_kcal_per_kg"]["value"], 7700.0)

    def test_duplicate_keys_rejected(self) -> None:
        p = AlgorithmParameter("k", 1.0, EvidenceStatus.HEURISTIC, "ref")
        with self.assertRaises(ValueError):
            AlgorithmVersionSet(semver="1.0.0", parameters=(p, p))


if __name__ == "__main__":
    unittest.main()
