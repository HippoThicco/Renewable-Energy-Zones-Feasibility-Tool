"""Geometry-to-verdict invariants for province-wide unscored outputs."""
import importlib.util
import base64
import io
import json
from pathlib import Path
import sys
import unittest

import numpy as np
from PIL import Image
from rasterio.transform import from_origin
from shapely.geometry import Point, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/screening"))
from provincial_run import occupancy_masks
from provincial_rules import classify_siting, decode_reasons, REQUIRED_CHECKS
from provincial_export import encode_profiles, tile_extent, WORLD_HALF


class ProvincialOutputGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads((ROOT / "data/screening/config/siting_matrix.json").read_text())

    def setUp(self):
        self.shape = (4, 4)
        self.transform = from_origin(0, 1000, 250, 250)
        self.domain = np.ones(self.shape, dtype=bool)
        self.coverage = {key: True for key in REQUIRED_CHECKS}

    def classified(self, geometries):
        touched, whole = occupancy_masks(geometries, self.shape, self.transform)
        result = classify_siting(self.spec, "solar", self.domain,
                                 {"occupied_buildings": whole.astype(bool),
                                  "physical_partial": (touched > 0) & (whole == 0)},
                                 coverage=self.coverage)
        return touched, whole, result

    def test_whole_polygon_interior_is_excluded(self):
        touched, whole, result = self.classified([box(100, 100, 900, 900)])
        self.assertEqual(int(whole[1, 1]), 1)
        self.assertEqual(int(result["status"][1, 1]), 1)
        self.assertIn("occupied_buildings", decode_reasons(result["reasons"][1, 1]))
        self.assertEqual(int(whole[0, 0]), 0)
        self.assertEqual(int(result["status"][0, 0]), 2)

    def test_isolated_building_never_excludes_its_full_cell(self):
        touched, whole, result = self.classified([box(350, 350, 370, 370)])
        self.assertEqual(int(touched.sum()), 1)
        self.assertEqual(int(whole.sum()), 0)
        self.assertEqual(int(np.count_nonzero(result["status"] == 1)), 0)
        self.assertEqual(int(result["status"][2, 1]), 2)
        self.assertIn("physical_partial", decode_reasons(result["reasons"][2, 1]))

    def test_station_point_never_excludes_a_whole_cell(self):
        touched, whole, result = self.classified([Point(375, 375)])
        self.assertEqual(int(touched.sum()), 1)
        self.assertEqual(int(whole.sum()), 0)
        self.assertEqual(int(result["status"][2, 1]), 2)

    def test_polygon_hole_is_not_filled(self):
        geometry = box(-50, -50, 1050, 1050).difference(box(300, 300, 700, 700))
        touched, whole, result = self.classified([geometry])
        self.assertEqual(int(whole[1, 1]), 0)
        self.assertEqual(int(whole[0, 0]), 1)
        self.assertEqual(int(result["status"][1, 1]), 2)
        self.assertEqual(int(result["status"][0, 0]), 1)

    def test_exact_grid_boundary_contact_is_conservative(self):
        touched, whole = occupancy_masks([box(250, 250, 750, 750)], self.shape, self.transform)
        self.assertGreater(int(touched.sum()), 0)
        self.assertEqual(int(whole.sum()), 0, "All four covered cells touch a source polygon boundary")

    def test_unknown_physical_coverage_blocks_pass(self):
        coverage = {**self.coverage, "physical_cover": False}
        result = classify_siting(self.spec, "wind", self.domain, {}, coverage=coverage)
        self.assertTrue(np.all(result["status"] == 2))
        self.assertIn("missing_physical_cover", decode_reasons(result["reasons"][1, 1]))

    def test_unknown_is_retained_under_verified_occupied_cell(self):
        result = classify_siting(self.spec, "solar", self.domain,
                                 {"occupied_buildings": True},
                                 coverage={**self.coverage, "physical_cover": False})
        self.assertTrue(np.all(result["status"] == 1))
        reasons = decode_reasons(result["reasons"][1, 1])
        self.assertIn("occupied_buildings", reasons)
        self.assertIn("missing_physical_cover", reasons)


class ProvincialDisplayEncodingTests(unittest.TestCase):
    def decode(self, encoded):
        rgba = np.asarray(Image.open(io.BytesIO(base64.b64decode(encoded))))
        rgb = rgba.astype("uint32")
        return (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2], rgba[..., 3]

    def test_profile_ids_roundtrip_all_three_bytes_without_interpolation(self):
        ids = np.array([[0, 1, 255, 256], [65535, 65536, 1000001, 2**24 - 1]], dtype="uint32")
        decoded, alpha = self.decode(encode_profiles(ids))
        np.testing.assert_array_equal(decoded, ids)
        np.testing.assert_array_equal(alpha, np.where(ids > 0, 255, 0))

    def test_profile_id_out_of_range_and_noninteger_rejected(self):
        for values in [np.array([[2**24]], dtype="uint32"), np.array([[-1, 1]], dtype="int32"),
                       np.array([[1.5]], dtype="float32")]:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    encode_profiles(values)

    def test_world_tile_extent_clamps_outer_edges(self):
        for zoom in [3, 9]:
            x0, y0, x1, y1, span = tile_extent((-WORLD_HALF, -WORLD_HALF, WORLD_HALF, WORLD_HALF), zoom)
            self.assertEqual((x0, y0, x1, y1), (0, 0, 2**zoom - 1, 2**zoom - 1))
            self.assertAlmostEqual(span * 2**zoom, 2 * WORLD_HALF)


if __name__ == "__main__":
    unittest.main()
