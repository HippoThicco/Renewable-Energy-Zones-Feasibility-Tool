"""Independent native-band assembly and inventory admission regression tests."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/screening"))
import regional_run
from regional_run import assemble_masks, require_regional_inventory, MANDATORY_NEW, MANDATORY_OLD
from regional_rules import classify_regional, REGIONAL_CHECKS

SPEC = json.loads((ROOT / "data/screening/config/siting_matrix.json").read_text())
SETTINGS = SPEC["regional_screening"]


class RegionalAssemblyTests(unittest.TestCase):
    def setUp(self):
        self.shape = (1, 4)
        self.fractions = np.zeros((11, *self.shape), "float32")
        self.fractions[1] = 1
        self.flags = np.zeros((9, *self.shape), "uint8")
        self.edge = np.zeros(self.shape, bool)
        self.old = {key: np.zeros((2, *self.shape), "uint8") for key in ("built_up", "buildings", "municipal", "airports", "crown")}
        self.new = {key: np.zeros((2, *self.shape), "uint8") for key in ("water", "roads", "odb_buildings", "building_review550", "airports_wind_review6000")}

    def masks(self, technology="wind"):
        return assemble_masks(self.fractions, self.flags, self.old, self.new, self.edge, technology, SETTINGS)

    def statuses(self, technology="wind"):
        return classify_regional(SPEC, technology, np.ones(self.shape, bool), self.masks(technology),
                                 coverage=dict.fromkeys(REGIONAL_CHECKS, True),
                                 provenance={"adopted_unwilling_municipality": SPEC["municipalities_policy"]["adopted_list_exclusion"]})["status"][0]

    def test_built_up_touch_excludes_even_without_an_interior_cell(self):
        self.old["built_up"][0, 0, 0] = 1
        self.assertEqual(int(self.old["built_up"][1].sum()), 0)
        np.testing.assert_array_equal(self.statuses(), [1, 3, 3, 3])
        np.testing.assert_array_equal(self.statuses("solar"), [1, 3, 3, 3])

    def test_actual_road_touch_is_an_exclusion_for_both_technologies(self):
        self.new["roads"][0, 0, 1] = 1
        for technology in ("wind", "solar"):
            np.testing.assert_array_equal(self.statuses(technology), [3, 1, 3, 3])

    def test_partial_buildings_are_amber_full_footprint_is_red(self):
        self.old["buildings"][0, 0, 0] = 1
        self.new["odb_buildings"][0, 0, 1] = 1
        self.new["odb_buildings"][:, 0, 2] = 1
        np.testing.assert_array_equal(self.statuses("solar"), [2, 2, 1, 3])
        m = self.masks()
        np.testing.assert_array_equal(m["physical_partial"][0], [True, True, False, False])

    def test_urban_half_cell_threshold_and_minor_native_urban_review(self):
        self.fractions[9, 0] = [.5, .499, 0, .95]
        self.flags[6, 0] = [1, 1, 0, 1]
        np.testing.assert_array_equal(self.statuses(), [1, 2, 3, 1])

    def test_minority_water_survives_raster_and_vector_assembly(self):
        self.flags[0, 0, 0] = 1
        self.new["water"][0, 0, 1] = 1
        np.testing.assert_array_equal(self.statuses(), [1, 1, 3, 3])

    def test_wind_proxy_envelopes_are_not_solar_buffers(self):
        self.new["building_review550"][0, 0, 0] = 1
        self.new["airports_wind_review6000"][0, 0, 1] = 1
        self.old["airports"][0, 0, 2] = 1
        # A consistent wind envelope must also contain the airport footprint.
        self.new["airports_wind_review6000"][0, 0, 2] = 1
        np.testing.assert_array_equal(self.statuses(), [2, 2, 2, 3])
        np.testing.assert_array_equal(self.statuses("solar"), [3, 3, 2, 3])

    def test_generic_forest_crop_and_crown_remain_context(self):
        self.flags[3, 0, 0] = 1
        self.flags[5, 0, 1] = 1
        self.old["crown"][0, 0, 2] = 1
        np.testing.assert_array_equal(self.statuses(), [3, 3, 3, 3])

    def test_specific_crown_policy_review_is_local_and_separate_from_generic_context(self):
        self.new["crown_context"] = np.ones((1, *self.shape), "uint8")
        self.new["crown_restrictive_review"] = np.zeros((1, *self.shape), "uint8")
        self.new["crown_restrictive_review"][0, 0, 1] = 1
        np.testing.assert_array_equal(self.statuses(), [3, 2, 3, 3])
        self.assertTrue(self.masks()["crown_policy_review"][0, 1])

    def test_direct_list_any_overlap_is_wind_no_without_full_cell_interior(self):
        self.old["municipal"][0, 0, 0] = 1
        np.testing.assert_array_equal(self.statuses(), [1, 3, 3, 3])
        np.testing.assert_array_equal(self.statuses("solar"), [3, 3, 3, 3])

    def test_prepared_inputs_require_success_path_and_digest(self):
        old = {"layers": {key: {"status": "ok", "path": key + ".tif", "sha256": "a" * 64, "touched_cells": 1} for key in MANDATORY_OLD}}
        new = {"layers": {key: {"status": "ok", "path": key + ".tif", "sha256": "a" * 64, "touched_cells": 1} for key in MANDATORY_NEW}}
        require_regional_inventory(old, new)
        for family, keys in (("old", MANDATORY_OLD), ("new", MANDATORY_NEW)):
            for key in keys:
                for field, value in (("status", "failed"), ("status", "running"), ("path", ""), ("sha256", None), ("sha256", "short"), ("touched_cells", 0), ("touched_cells", None)):
                    a, b = deepcopy(old), deepcopy(new)
                    (a if family == "old" else b)["layers"][key][field] = value
                    with self.subTest(family=family, key=key, field=field, value=value), self.assertRaises(ValueError):
                        require_regional_inventory(a, b)
                a, b = deepcopy(old), deepcopy(new)
                del (a if family == "old" else b)["layers"][key]
                with self.subTest(family=family, key=key, missing=True), self.assertRaises(ValueError):
                    require_regional_inventory(a, b)

    def test_real_content_change_cannot_pass_a_stale_prepared_hash(self):
        with TemporaryDirectory(prefix="rez-regional-admission-") as temporary:
            path = Path(temporary) / "evidence.bin"
            path.write_bytes(b"original evidence")
            record = {"status": "ok", "path": "temporary-evidence", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            with patch.object(regional_run, "owned", return_value=path):
                self.assertEqual(regional_run.verify_record(record), path)
                path.write_bytes(b"changed evidence")
                with self.assertRaisesRegex(ValueError, "changed"):
                    regional_run.verify_record(record)


if __name__ == "__main__":
    unittest.main()
