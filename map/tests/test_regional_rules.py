"""Independent preliminary-screen outcomes, precedence and evidence checks."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/screening"))
from regional_rules import classify_regional, decode_regional_reasons, REGIONAL_CHECKS

SPEC = json.loads((ROOT / "data/screening/config/siting_matrix.json").read_text())


def complete():
    return dict.fromkeys(REGIONAL_CHECKS, True)


def adoption_provenance():
    return {"adopted_unwilling_municipality": deepcopy(SPEC["municipalities_policy"]["adopted_list_exclusion"])}


class RegionalRulesTests(unittest.TestCase):
    def classify(self, masks=None, *, technology="wind", coverage=None, spec=None, domain=None, provenance=None):
        return classify_regional(spec or SPEC, technology,
            np.array([True, True, False]) if domain is None else domain, masks,
            coverage=complete() if coverage is None else coverage,
            provenance=adoption_provenance() if provenance is None else provenance)

    def test_each_missing_inventory_is_local_amber_not_provincewide(self):
        for key in REGIONAL_CHECKS:
            with self.subTest(check=key):
                r = self.classify(coverage={**complete(), key: [True, False, False]})
                np.testing.assert_array_equal(r["status"], [3, 2, 0])
                np.testing.assert_array_equal(r["detail_state"], [4, 2, 0])
                self.assertNotIn("missing_regional_" + key, decode_regional_reasons(r["reasons"][0]))
                self.assertIn("missing_regional_" + key, decode_regional_reasons(r["reasons"][1]))
                self.assertEqual(int(r["reasons"][2]), 0)

    def test_omitted_inventory_gates_are_unknown(self):
        r = self.classify(coverage={})
        np.testing.assert_array_equal(r["status"], [2, 2, 0])
        self.assertTrue({"missing_regional_" + key for key in REGIONAL_CHECKS}.issubset(decode_regional_reasons(r["reasons"][0])))

    def test_adopted_wind_no_go_overrides_unknowns_but_retains_every_reason(self):
        r = self.classify({"wco_direct_listing": [True, False, True], "wetlands": True}, coverage={})
        np.testing.assert_array_equal(r["status"], [1, 2, 0])
        reasons = decode_regional_reasons(r["reasons"][0])
        self.assertTrue({"adopted_unwilling_municipality", "wetlands", "missing_regional_land_cover"}.issubset(reasons))
        self.assertEqual(r["reason_catalog"]["adopted_unwilling_municipality"]["basis"], "study")
        self.assertEqual(r["reason_catalog"]["adopted_unwilling_municipality"]["evidence"]["publication_month"], "2025-09")

    def test_wind_municipal_list_cannot_change_solar(self):
        baseline = self.classify(technology="solar")
        listed = self.classify({"wco_direct_listing": True}, technology="solar")
        np.testing.assert_array_equal(baseline["status"], listed["status"])
        np.testing.assert_array_equal(baseline["reasons"], listed["reasons"])
        np.testing.assert_array_equal(listed["status"], [3, 3, 0])

    def test_municipal_study_adoption_must_match_the_declared_source(self):
        for key, value in (("source_sha256", "different"), ("enabled", False), ("technology", "solar"), ("user_instruction", "")):
            with self.subTest(key=key):
                spec = deepcopy(SPEC)
                spec["municipalities_policy"]["adopted_list_exclusion"][key] = value
                with self.assertRaises(ValueError):
                    self.classify({"wco_direct_listing": True}, spec=spec)

    def test_context_bits_remain_on_potential_without_forcing_amber(self):
        r = self.classify({"crown": True, "crop_woodland": True, "agricultural_cover_context": True})
        np.testing.assert_array_equal(r["status"], [3, 3, 0])
        for key in ("crown", "crop_woodland", "agricultural_cover_context"):
            self.assertIn(key, decode_regional_reasons(r["reasons"][0]))
            self.assertEqual(r["reason_catalog"][key]["state"], "context")
        self.assertTrue(r["metadata"]["due_diligence"])
        self.assertFalse(r["metadata"]["green_is_legal_clearance"])
        self.assertEqual(r["metadata"]["agricultural_profile"], "general_ontario")

    def test_known_agriculture_and_ecological_features_still_need_local_review(self):
        for key in ("agricultural_land_base", "specialty_crops", "protected", "wetlands", "natural_heritage", "reserve"):
            with self.subTest(key=key):
                r = self.classify({key: [True, False, False]})
                np.testing.assert_array_equal(r["status"], [2, 3, 0])
                self.assertIn(key, decode_regional_reasons(r["reasons"][0]))

    def test_wind_proxies_are_local_study_reviews_not_legal_exclusions(self):
        r = self.classify({"receptor_review": [True, False, False], "airports": [False, True, False]})
        np.testing.assert_array_equal(r["status"], [2, 2, 0])
        for key in ("receptor_review", "airports"):
            self.assertEqual(r["reason_catalog"][key]["state"], "conditional")
            self.assertEqual(r["reason_catalog"][key]["basis"], "study")
        solar = self.classify({"receptor_review": True}, technology="solar")
        np.testing.assert_array_equal(solar["status"], [3, 3, 0])
        self.assertNotIn("receptor_review", decode_regional_reasons(solar["reasons"][0]))

    def test_study_exclusions_dominate_mixed_cell_review_without_discarding_it(self):
        for key in ("built_up", "mapped_road_cell", "water", "occupied_buildings"):
            with self.subTest(key=key):
                r = self.classify({key: [True, False, False], "physical_partial": True})
                np.testing.assert_array_equal(r["status"], [1, 2, 0])
                self.assertIn("physical_partial", decode_regional_reasons(r["reasons"][0]))

    def test_blocks_match_whole_array_and_inputs_are_not_mutated(self):
        domain = np.array([[True, True, False], [True, True, True]])
        masks = {"built_up": np.array([[True, False, True], [False, False, False]]),
                 "crown": np.array([[False, True, False], [True, True, False]]),
                 "wco_direct_listing": np.array([[False, False, False], [True, False, False]])}
        coverage = {**complete(), "water_inventory": np.array([[False, True, False], [False, True, True]])}
        before = deepcopy(masks)
        whole = self.classify(masks, coverage=coverage, domain=domain)
        parts = [self.classify({key: val[i:i+1] for key, val in masks.items()},
                              coverage={key: val[i:i+1] if isinstance(val, np.ndarray) else val for key, val in coverage.items()},
                              domain=domain[i:i+1]) for i in range(2)]
        for key in ("status", "detail_state", "reasons"):
            np.testing.assert_array_equal(whole[key], np.concatenate([part[key] for part in parts]))
        for key in masks:
            np.testing.assert_array_equal(masks[key], before[key])

    def test_rejects_unsupported_inputs_and_nonpreliminary_scope(self):
        for kwargs in ({"masks": {"score": True}}, {"coverage": {"land_cover": [True]}},
                       {"masks": {"water": [1, 0, float("nan")]}},
                       {"provenance": {"water": {"public": False}}}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.classify(**kwargs)
        for field, value in (("enabled", False), ("green_is_legal_clearance", True)):
            spec = deepcopy(SPEC); spec["regional_screening"][field] = value
            with self.assertRaises(ValueError):
                self.classify(spec=spec)


if __name__ == "__main__":
    unittest.main()
