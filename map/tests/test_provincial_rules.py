"""Meaningful precedence, evidence and block-independence checks."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

import numpy as np

from tools.screening.provincial_rules import (
    REQUIRED_CHECKS, LT2_REQUIRED_CHECKS, classify_siting, decode_reasons,
)

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / "data/screening/config/siting_matrix.json").read_text())


def complete():
    return {key: True for key in REQUIRED_CHECKS}


def designation():
    return {"designation_verified": True, "effective_date": "2026-11-25",
            "source_url": "https://example.gov/official-plan", "public": True}


def municipal():
    return {"municipality_id": "123", "technology": "wind", "resolution_or_policy_identifier": "2026-1",
            "source_url": "https://example.gov/council/2026-1", "decision_date": "2026-01-01",
            "verified_current_as_of": "2026-11-25", "geographic_or_project_scope": "municipality_wide",
            "assessment_scope": "municipality_wide", "position": "no_go",
            "superseded_or_rescinded_check": "verified_not_superseded_or_rescinded",
            "study_adoption_record": "User-directed technology-specific study policy",
            "primary_source": True, "public": True}


class ProvincialRulesTests(unittest.TestCase):
    def run_case(self, masks=None, *, technology="wind", **kwargs):
        return classify_siting(SPEC, technology, np.array([True, True, False]), masks, **kwargs)

    def test_default_missing_evidence_never_green(self):
        r = self.run_case()
        np.testing.assert_array_equal(r["status"], [2, 2, 0])
        np.testing.assert_array_equal(r["detail_state"], [2, 2, 0])
        self.assertIn("missing_aviation", decode_reasons(r["reasons"][0]))
        self.assertEqual(int(r["reasons"][2]), 0)

    def test_known_exclusion_keeps_unknown_and_conditional_reasons(self):
        r = self.run_case({"built_up": [True, False, True], "wetlands": True})
        np.testing.assert_array_equal(r["status"], [1, 2, 0])
        self.assertTrue({"built_up", "wetlands", "missing_receptors"}.issubset(decode_reasons(r["reasons"][0])))

    def test_complete_checks_pass_and_reviews_remain_amber(self):
        r = self.run_case({"wetlands": [False, True, False]}, coverage=complete())
        np.testing.assert_array_equal(r["status"], [3, 2, 0])
        np.testing.assert_array_equal(r["detail_state"], [4, 3, 0])

    def test_partial_occupation_and_boundary_cells_are_not_whole_cell_exclusions(self):
        r = self.run_case({"physical_partial": [True, False, False],
                           "boundary_edge": [False, True, False]}, coverage=complete())
        np.testing.assert_array_equal(r["status"], [2, 2, 0])
        np.testing.assert_array_equal(r["detail_state"], [3, 2, 0])

    def test_resource_proximity_soil_and_slope_do_not_influence_results(self):
        base = self.run_case(coverage=complete())
        r = self.run_case({"wind": [0, 100, float("nan")], "solar": 0, "soil_cli": True,
                           "slope": 89, "roads": 100000, "hydro_lines": False},
                          coverage={**complete(), "grid_capacity": False},
                          context={"resource_score": 0, "weights": [0, 1], "road_distance": 900000,
                                   "grid_distance": 999999, "generation": None})
        np.testing.assert_array_equal(base["status"], r["status"])
        np.testing.assert_array_equal(base["reasons"], r["reasons"])

    def test_unknown_coverage_is_not_empty_features(self):
        c = complete(); c["physical_cover"] = [True, False, False]
        r = self.run_case({"water": False}, coverage=c)
        np.testing.assert_array_equal(r["status"], [3, 2, 0])

    def test_no_legal_exclusion_without_applicability_evidence(self):
        r = self.run_case({"verified_legal_no": True}, coverage=complete())
        np.testing.assert_array_equal(r["status"], [2, 2, 0])
        self.assertIn("legal_applicability_unverified", decode_reasons(r["reasons"][0]))
        evidence = {"verified_applicable": True, "public": True, "technology": "wind",
                    "rule_identifier": "applicable provision", "project_component": "turbine",
                    "as_of_date": "2026-11-25", "source_ids": ["REA"]}
        r = self.run_case({"verified_legal_no": True}, coverage=complete(), provenance={"verified_legal_no": evidence})
        self.assertEqual(r["status"][0], 1)
        r = self.run_case({"verified_legal_no": True}, technology="solar", coverage=complete(), provenance={"verified_legal_no": evidence})
        self.assertEqual(r["status"][0], 2)

    def test_wco_is_unknown_wind_only(self):
        p = {"wco_direct_listing": {"source_url": "https://example.org/wco.pdf", "data_date": "2025-09", "public": True}}
        wind = self.run_case({"wco_direct_listing": True}, coverage=complete(), provenance=p)
        solar = self.run_case({"wco_direct_listing": True}, technology="solar", coverage=complete(), provenance=p)
        self.assertEqual(wind["status"][0], 2)
        self.assertEqual(solar["status"][0], 3)
        self.assertEqual(wind["reason_catalog"]["wco_direct_listing"]["evidence"]["data_date"], "2025-09")

    def test_municipal_requires_primary_current_technology_and_scope(self):
        e = municipal()
        r = self.run_case({"municipal_no_go": True}, coverage=complete(), provenance={"municipal_no_go": e})
        self.assertEqual(r["status"][0], 1)
        for field, bad in (("primary_source", False), ("technology", "solar"),
                           ("geographic_or_project_scope", "one_project"),
                           ("verified_current_as_of", "2025-09-01"),
                           ("superseded_or_rescinded_check", "not_checked"), ("study_adoption_record", "")):
            with self.subTest(field=field):
                broken = {**e, field: bad}
                r = self.run_case({"municipal_no_go": True}, coverage=complete(), provenance={"municipal_no_go": broken})
                self.assertEqual(r["status"][0], 2)

    def test_general_agriculture_not_procurement_exclusion(self):
        for tech in ("wind", "solar"):
            r = self.run_case({"current_specialty_crop": True, "current_prime_agriculture": True},
                              technology=tech, coverage=complete(),
                              provenance={"current_specialty_crop": designation(), "current_prime_agriculture": designation()})
            self.assertEqual(r["status"][0], 2)
            self.assertEqual(r["detail_state"][0], 3)
            self.assertIsNone(r["lt2_agricultural_status"])

    def test_lt2_requires_site_date_and_verified_designation(self):
        for missing in ("lt2_project_site", "lt2_designation_date", "current_agricultural_designations"):
            coverage = {**complete(), **dict.fromkeys(LT2_REQUIRED_CHECKS, True), missing: False}
            r = self.run_case({"current_prime_agriculture": True}, technology="solar", coverage=coverage,
                              provenance={"current_prime_agriculture": designation()}, agricultural_profile="published_LT2_overlay")
            self.assertEqual(r["lt2_agricultural_status"][0], 2)
            self.assertNotIn("lt2_solar_prime_no", decode_reasons(r["reasons"][0]))
        r = self.run_case({"current_prime_agriculture": True}, technology="solar",
                          coverage={**complete(), **dict.fromkeys(LT2_REQUIRED_CHECKS, True)}, agricultural_profile="published_LT2_overlay")
        self.assertEqual(r["lt2_agricultural_status"][0], 2)

    def test_lt2_technology_distinction_and_general_result_preserved(self):
        c = {**complete(), **dict.fromkeys(LT2_REQUIRED_CHECKS, True)}
        for tech, expected in (("wind", 2), ("solar", 1)):
            r = self.run_case({"current_prime_agriculture": True}, technology=tech, coverage=c,
                              provenance={"current_prime_agriculture": designation()}, agricultural_profile="published_LT2_overlay")
            self.assertEqual(r["lt2_agricultural_status"][0], expected)
            self.assertEqual(r["general_status"][0], 2)
        r = self.run_case({"current_specialty_crop": True}, coverage=c,
                          provenance={"current_specialty_crop": designation()}, agricultural_profile="published_LT2_overlay")
        self.assertEqual(r["lt2_agricultural_status"][0], 1)

    def test_historic_agriculture_never_becomes_lt2_exclusion(self):
        r = self.run_case({"agricultural_land_base": True, "specialty_crops": True}, technology="solar",
                          agricultural_profile="published_LT2_overlay")
        self.assertEqual(r["status"][0], 2)
        self.assertNotIn("lt2_solar_prime_no", decode_reasons(r["reasons"][0]))
        self.assertNotIn("lt2_specialty_no", decode_reasons(r["reasons"][0]))

    def test_optional_protected_avoidance_requires_record_and_is_study(self):
        base = self.run_case({"protected": True}, coverage=complete())
        self.assertEqual(base["status"][0], 2)
        r = self.run_case({"protected": True}, coverage=complete(),
                          study_avoidance={"protected_footprints": {"adoption_record": "Explicit study choice", "adopted_on": "2026-11-25"}})
        self.assertEqual(r["status"][0], 1)
        self.assertEqual(r["reason_catalog"]["protected_study_avoidance"]["basis"], "study")
        with self.assertRaises(ValueError):
            self.run_case(study_avoidance={"protected_footprints": {"adopted_on": "2026-11-25"}})

    def test_block_execution_matches_whole_array_without_mutation(self):
        d = np.array([[True, True, False], [True, True, True]])
        m = {"water": np.array([[True, False, False], [False, False, False]]),
             "wetlands": np.array([[False, True, True], [False, True, False]])}
        c = {**complete(), "aviation": np.array([[True, True, False], [False, True, True]])}
        before = {k: v.copy() for k, v in m.items()}
        all_result = classify_siting(SPEC, "solar", d, m, coverage=c)
        parts = [classify_siting(SPEC, "solar", d[i:i+1], {k: v[i:i+1] for k, v in m.items()},
                                coverage={k: v[i:i+1] if isinstance(v, np.ndarray) else v for k, v in c.items()}) for i in range(2)]
        for key in ("status", "detail_state", "reasons"):
            np.testing.assert_array_equal(all_result[key], np.concatenate([r[key] for r in parts]))
        for k in m:
            np.testing.assert_array_equal(m[k], before[k])

    def test_rejects_nan_wrong_shapes_unknown_keys_nonpublic_and_scoring(self):
        for kwargs in ({"masks": {"water": [1, 0, float("nan")]}},
                       {"coverage": {"aviation": [True, False]}},
                       {"masks": {"urban_typo": True}},
                       {"provenance": {"water": {"public": False}}}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.run_case(**kwargs)
        spec = deepcopy(SPEC); spec["scoring_enabled"] = True
        with self.assertRaises(ValueError):
            classify_siting(spec, "wind", np.array([True]))


if __name__ == "__main__":
    unittest.main()
