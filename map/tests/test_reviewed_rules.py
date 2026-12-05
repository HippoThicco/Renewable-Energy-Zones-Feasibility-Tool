"""Acceptance checks for the user's reviewed preliminary study decisions."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/screening"))
from reviewed_rules import (classify_reviewed, decode_reviewed_bits,
                            EXCLUSION_KEYS, FLAG_KEYS, MASK_KEYS, REVIEW_BITS)


class ReviewedRuleTests(unittest.TestCase):
    def classify(self, masks=None, flags=None, technology="wind", domain=None):
        return classify_reviewed(technology, np.array([True, True, False]) if domain is None else domain,
                                 masks, flags)

    def test_precedence_keeps_all_reasons_and_clips_to_domain(self):
        result = self.classify({"unwilling_municipality": [True, False, True],
                                "dense_built_up": [True, False, True],
                                "unresolved_geometry": [True, True, True]},
                               {"soil_missing": [True, True, True], "buildings": [True, True, True]})
        np.testing.assert_array_equal(result["status"], [1, 2, 0])
        self.assertEqual(decode_reviewed_bits(result["exclusion_bits"][0], "exclusion"),
                         ["unwilling_municipality", "dense_built_up"])
        self.assertIn("unresolved_geometry", decode_reviewed_bits(result["review_bits"][0], "review"))
        self.assertEqual(int(result["exclusion_bits"][2]), 0)
        self.assertEqual(int(result["review_bits"][2]), 0)
        self.assertEqual(result["counts"]["domain"], 2)
        self.assertEqual(result["counts"]["exclusion_reasons"]["dense_built_up"], 1)

    def test_wind_municipality_list_and_airport_buffer_do_not_exclude_solar(self):
        masks = {"unwilling_municipality": [True, False, False],
                 "airport_buffer_10km": [False, True, False]}
        np.testing.assert_array_equal(self.classify(masks)["status"], [1, 1, 0])
        result = self.classify(masks, technology="solar")
        np.testing.assert_array_equal(result["status"], [3, 3, 0])
        self.assertFalse(result["exclusion_bits"].any())

    def test_airport_footprint_excludes_both_but_remainder_review_does_not(self):
        for technology in ("wind", "solar"):
            with self.subTest(technology=technology):
                result = self.classify({"airport_footprint": [True, False, False]},
                                       {"aviation_review": [True, True, False]}, technology)
                np.testing.assert_array_equal(result["status"], [1, 3, 0])
                self.assertIn("aviation_review", decode_reviewed_bits(result["review_bits"][1], "review"))

    def test_prime_and_candidate_designations_are_solar_only(self):
        for designation in ("prime_agricultural_area", "candidate_agricultural_area"):
            masks = {designation: [True, False, False]}
            flags = {"agriculture_review": [True, False, False]}
            np.testing.assert_array_equal(self.classify(masks, flags)["status"], [3, 3, 0])
            np.testing.assert_array_equal(self.classify(masks, flags, "solar")["status"], [1, 3, 0])
        for technology in ("wind", "solar"):
            np.testing.assert_array_equal(self.classify({"specialty_crops": [True, False, False]},
                                                        technology=technology)["status"], [1, 3, 0])

    def test_soil_exclusion_is_not_overridden_by_mixed_organic_or_missing_flags(self):
        # The builder resolves exact soil component membership. A known hard
        # exclusion from finer geometry wins over overlapping context polygons.
        for flag in ("soil_mixed", "soil_organic", "soil_missing"):
            for technology in ("wind", "solar"):
                result = self.classify({"soil_classes_1_3": [True, False, False]},
                                       {flag: [True, True, False]}, technology)
                np.testing.assert_array_equal(result["status"], [1, 3, 0])

    def test_all_later_review_flags_are_nonblocking_even_together(self):
        flags = {key: np.ones(3, dtype=bool) for key in FLAG_KEYS}
        for technology in ("wind", "solar"):
            result = self.classify(flags=flags, technology=technology)
            np.testing.assert_array_equal(result["status"], [3, 3, 0])
            self.assertEqual(set(decode_reviewed_bits(result["review_bits"][0], "review")), FLAG_KEYS)

    def test_local_road_and_isolated_building_do_not_reinstate_old_barriers(self):
        result = self.classify({"major_highway_footprint": [False, True, False]},
                               {"ordinary_roads": [True, True, False], "buildings": [True, False, False]})
        np.testing.assert_array_equal(result["status"], [3, 1, 0])
        # Road-cell exclusion is an explicit opt-in comparison rule. The
        # ordinary_roads review flag above remains nonblocking by itself.
        for removed in ("occupied_buildings", "receptor_review", "airports"):
            with self.subTest(removed=removed), self.assertRaises(ValueError):
                self.classify({removed: np.zeros(3, dtype=bool)})

    def test_equipment_and_corridor_occupancy_do_not_expand_to_surroundings(self):
        for key in ("generation_equipment_footprint", "turbine_equipment_footprint",
                    "station_equipment_footprint", "transmission_corridor"):
            for technology in ("wind", "solar"):
                result = self.classify({key: [True, False, False]},
                                       {"infrastructure_geometry_unverified": [False, True, False]}, technology)
                np.testing.assert_array_equal(result["status"], [1, 3, 0])
                self.assertEqual(result["counts"]["exclusion_reasons"][key], 1)

    def test_crown_prohibitions_are_technology_specific_and_unclear_policy_nonblocking(self):
        masks = {"crown_prohibition_wind": [True, False, False],
                 "crown_prohibition_solar": [False, True, False]}
        flags = {"crown_policy_unresolved": [True, True, False]}
        np.testing.assert_array_equal(self.classify(masks, flags)["status"], [1, 3, 0])
        np.testing.assert_array_equal(self.classify(masks, flags, "solar")["status"], [3, 1, 0])

    def test_new_environmental_exclusions_dominate_missing_cover(self):
        for key in ("dense_built_up", "water", "wetlands", "protected", "ansi",
                    "natural_heritage", "forest_woodland", "reserve"):
            for technology in ("wind", "solar"):
                result = self.classify({key: [True, False, False]},
                                       {"landcover_missing": [True, True, False]}, technology)
                np.testing.assert_array_equal(result["status"], [1, 3, 0])

    def test_chunking_and_dictionary_order_cannot_change_results_or_inputs(self):
        domain = np.array([[True, True, False], [True, True, True]])
        masks = {"water": np.array([[True, False, True], [False, False, False]]),
                 "unresolved_geometry": np.array([[True, True, True], [False, False, False]]),
                 "unwilling_municipality": np.array([[False, False, False], [False, True, False]])}
        flags = {"soil_missing": np.ones_like(domain)}
        saved = deepcopy((domain, masks, flags))
        whole = self.classify(masks, flags, domain=domain)
        reversed_result = self.classify(dict(reversed(list(masks.items()))), flags, domain=domain)
        parts = [self.classify({key: value[i:i+1] for key, value in masks.items()},
                              {key: value[i:i+1] for key, value in flags.items()},
                              domain=domain[i:i+1]) for i in range(2)]
        for key, dtype in (("status", "uint8"), ("exclusion_bits", "uint64"), ("review_bits", "uint64")):
            self.assertEqual(whole[key].dtype, np.dtype(dtype))
            np.testing.assert_array_equal(whole[key], np.concatenate([part[key] for part in parts]))
            np.testing.assert_array_equal(whole[key], reversed_result[key])
        np.testing.assert_array_equal(domain, saved[0])
        for key, value in masks.items():
            np.testing.assert_array_equal(value, saved[1][key])
        for key, value in flags.items():
            np.testing.assert_array_equal(value, saved[2][key])

    def test_no_scores_no_clearance_and_all_status_counts_partition_domain(self):
        result = self.classify({"unresolved_geometry": [True, False, False]})
        self.assertEqual(sum(result["counts"][key] for key in ("excluded", "unresolved", "potential")), 2)
        self.assertFalse(result["metadata"]["scoring_enabled"])
        self.assertFalse(result["metadata"]["ranking_enabled"])
        self.assertFalse(result["metadata"]["green_is_legal_clearance"])
        self.assertFalse(result["metadata"]["coverage_verified_by_classifier"])

    def test_strict_validation_rejects_broadcasting_numeric_masks_and_unknown_names(self):
        for value in (True, [1, 0, 0], [0.0, 1.0, np.nan], [True], [[True, True, False]],
                      np.ma.array([True, False, False], mask=[True, False, False])):
            for key in ("water", "crown_prohibition_solar"):
                with self.subTest(value=value, key=key), self.assertRaises(ValueError):
                    self.classify({key: value})
        for domain in (True, [1, 0, 1], [True, None]):
            with self.subTest(domain=domain), self.assertRaises(ValueError):
                self.classify(domain=domain)
        for kwargs in ({"masks": {"soil_missing": [True, True, False]}},
                       {"flags": {"water": [True, True, False]}},
                       {"flags": {"unresolved_geometry": [True, True, False]}},
                       {"flags": {"score": [True, True, False]}},
                       {"masks": []}, {"flags": []}, {"technology": "offshore"},
                       {"technology": np.array(["wind"])}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.classify(**kwargs)

    def test_registry_bits_decode_and_unknown_bits_cannot_hide(self):
        self.assertEqual(MASK_KEYS, EXCLUSION_KEYS | {"unresolved_geometry"})
        for channel, key in (("exclusion", "water"), ("review", "soil_missing")):
            result = self.classify({"water": [True, False, False]}, {"soil_missing": [True, False, False]})
            entry = result["catalog"][key]
            self.assertEqual(entry["channel"], channel)
            self.assertIn(key, decode_reviewed_bits(int(entry["bitmask"]), channel))
        for value, channel in ((-1, "review"), (1 << len(REVIEW_BITS), "review"),
                               (True, "review"), (1.5, "review"), (0, "other")):
            with self.subTest(value=value, channel=channel), self.assertRaises(ValueError):
                decode_reviewed_bits(value, channel)


if __name__ == "__main__":
    unittest.main()
