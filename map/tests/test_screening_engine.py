"""Independent analytical invariants for the provisional screening engine."""
from pathlib import Path
import copy
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

import geopandas as gpd
import numpy as np
import rasterio
from affine import Affine
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely.geometry import LineString, box, mapping, shape
from shapely.ops import transform as transform_geometry

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "screening"))
from run_pilot import CORE_VECTORS, Pilot, combine_scores, distances, separated_positions
import prepare


def synthetic_pilot():
    """Small ideal area with complete acquisition but no regulatory clearance."""
    pilot = Pilot.__new__(Pilot)
    pilot.rules = json.loads((ROOT / "data/screening/config/pilot_rules.json").read_text())
    pilot.transform = from_origin(500000, 4900000, 100, 100)
    pilot.grid = {"height": 10, "width": 10, "cell_size_m": 100, "crs": "EPSG:26917",
                  "transform": list(pilot.transform)[:6], "bounds": [500000, 4899000, 501000, 4900000],
                  "region": mapping(box(500000, 4899000, 501000, 4900000))}
    pilot.mask = np.ones((10, 10), dtype=bool)
    pilot.rasters = {"wind": np.full((10, 10), 8.5), "solar": np.full((10, 10), 4.0),
                     "slope": np.zeros((10, 10)), "crop_cover": np.full((10, 10), 30.)}
    pilot.vectors = {name: gpd.GeoDataFrame(geometry=[], crs=26917)
                     for name in CORE_VECTORS | {"hydro_lines", "hydro_sites"}}
    pilot.distance = {name: np.full((10, 10), 100.)
                      for name in ["hydro_lines", "hydro_sites", "roads", "wind_turbines", "clean_generation"]}
    pilot.agriculture_masks = {key: np.zeros((10, 10), dtype=bool) for key in ["prime", "candidate", "specialty"]}
    pilot.synthetic_masks = {}
    pilot.layer_mask = lambda name, buffer_m=0: pilot.synthetic_masks.get(name, np.zeros((10, 10), dtype=bool))
    return pilot


class ScreeningEngineTests(unittest.TestCase):
    def test_mandatory_exclusion_wins_over_high_score(self):
        pilot = synthetic_pilot()
        water = np.zeros((10, 10), dtype=bool)
        water[3, 4] = True
        pilot.synthetic_masks["water"] = water
        for technology in ["wind", "solar"]:
            result = pilot.evaluate(technology)
            self.assertGreater(result["score"][3, 4], 90)
            self.assertTrue(result["excluded"][3, 4])
            self.assertFalse(result["selected"][3, 4])

    def test_numeric_landcover_physical_exclusions_cannot_be_outweighed(self):
        pilot = synthetic_pilot()
        forbidden = pilot.rules["landcover"]["physical_exclusion_codes"]
        for index, code in enumerate(forbidden):
            pilot.rasters["crop_cover"][2, index] = code
        for technology in ["wind", "solar"]:
            result = pilot.evaluate(technology)
            self.assertTrue(result["excluded"][2, :len(forbidden)].all())
            self.assertFalse(result["selected"][2, :len(forbidden)].any())

    def test_unknown_resource_and_unlisted_cover_remain_unknown(self):
        pilot = synthetic_pilot()
        pilot.rasters["wind"][1, 1] = np.nan
        pilot.rasters["crop_cover"][2, 2] = 255
        pilot.rasters["crop_cover"][2, 3] = 10  # Cloud is not a land class.
        result = pilot.evaluate("wind")
        for row, col in [(1, 1), (2, 2), (2, 3)]:
            self.assertFalse(result["known"][row, col])
            self.assertFalse(result["selected"][row, col])
        self.assertTrue(result["selected"][5, 5])

    def test_missing_required_inventory_cannot_look_clear(self):
        pilot = synthetic_pilot()
        del pilot.vectors["buildings"]
        result = pilot.evaluate("wind")
        self.assertFalse(result["known"].any())
        self.assertFalse(result["selected"].any())
        self.assertIn("buildings", result["summary"]["missing_required_datasets"])

    def test_unknown_criterion_survives_zero_weight_sensitivity(self):
        score = combine_scores({"resource": np.array([np.nan, 100.]), "access": np.array([100., 100.])},
                               {"resource": 0., "access": 1.})
        self.assertTrue(np.isnan(score[0]))
        self.assertEqual(score[1], 100)

    def test_prime_agriculture_differs_by_technology(self):
        pilot = synthetic_pilot()
        pilot.agriculture_masks["prime"][3, 3] = True
        self.assertFalse(pilot.evaluate("wind")["excluded"][3, 3])
        self.assertTrue(pilot.evaluate("solar")["excluded"][3, 3])

    def test_trial_positions_obey_spacing(self):
        rows, cols = np.indices((10, 10))
        found = separated_positions(rows.ravel(), cols.ravel(), np.ones(100),
                                    from_origin(500000, 4900000, 100, 100), 600.)
        self.assertGreaterEqual(len(found), 2)
        for i, a in enumerate(found):
            for b in found[i + 1:]:
                self.assertGreaterEqual(np.hypot(a[2] - b[2], a[3] - b[3]), 600 - 1e-7)

    def test_distance_is_metric_and_capped(self):
        pilot = synthetic_pilot()
        line = LineString([(500000, 4898000), (500000, 4901000)])
        values = distances([line], pilot.grid, pilot.mask, 500)
        self.assertAlmostEqual(values[0, 0], 50.)
        self.assertAlmostEqual(values[0, 4], 450.)
        self.assertAlmostEqual(values[0, 9], 500.)

    def test_solar_diagonal_cells_do_not_form_contiguous_patch(self):
        pilot = synthetic_pilot()
        result = pilot.evaluate("solar")
        result["selected"][:] = False
        result["selected"][1, 1] = True
        result["selected"][2, 2] = True
        result["settings"]["min_patch_ha"] = 2
        features, _, _ = pilot.candidates("solar", result)
        self.assertEqual(features, [])

    def test_candidate_status_stays_provisional(self):
        pilot = synthetic_pilot()
        result = pilot.evaluate("solar")
        result["settings"]["min_patch_ha"] = 2
        features, _, checks = pilot.candidates("solar", result)
        self.assertTrue(features)
        self.assertTrue(all("PROVISIONAL" in item["properties"]["status"] for item in features))
        self.assertTrue(all(item["unknown_cell_overlap"] == item["excluded_cell_overlap"] == 0 for item in checks))

    def test_candidate_boundary_is_clipped_and_area_uses_clipped_geometry(self):
        pilot = synthetic_pilot()
        # Both edge-cell centres remain within the region, but their outer 25 m
        # strips lie outside it and must not appear in an exported candidate.
        region = box(500025, 4899000, 500975, 4900000)
        pilot.grid["region"] = mapping(region)
        result = pilot.evaluate("solar")
        result["settings"]["min_patch_ha"] = 2
        features, _, _ = pilot.candidates("solar", result)
        self.assertEqual(len(features), 1)
        feature = features[0]
        to_metric = Transformer.from_crs(4326, 26917, always_xy=True).transform
        exported = transform_geometry(to_metric, shape(feature["geometry"]))
        self.assertLess(exported.difference(region.buffer(1e-5)).area, 1e-4)
        self.assertAlmostEqual(feature["properties"]["qualifying_area_ha"], 95.)
        self.assertEqual(feature["properties"]["selected_cell_area_ha"], 100.)

    def test_native_minority_water_and_unknown_pixels_survive_coarsening(self):
        # Majority cover is favourable throughout. Minority 30 m source pixels
        # must still exclude/flag their 100 m cell through independent masks.
        with tempfile.TemporaryDirectory(prefix="rez-raster-check-") as directory:
            temp = Path(directory)
            source_path = temp / "crop30m.tif"
            original = np.full((10, 10), 30, dtype="uint8")
            original[2, 2] = 20  # Water in upper-left coarse cell.
            original[2, 5] = 10  # Cloud in upper-right coarse cell.
            original[5, 2] = 0   # Unclassified in lower-left coarse cell.
            with rasterio.open(source_path, "w", driver="GTiff", width=10, height=10, count=1,
                               dtype="uint8", crs=26917,
                               transform=from_origin(500000, 4900030, 30, 30)) as source:
                source.write(original, 1)
            grid = {"height": 2, "width": 2, "crs": "EPSG:26917",
                    "transform": list(from_origin(500030, 4900000, 100, 100))[:6],
                    "bounds": [500030, 4899800, 500230, 4900000]}
            rules = synthetic_pilot().rules
            with patch.object(prepare, "validate_input", return_value=(source_path, "test-digest")), \
                 patch.object(prepare, "relative", side_effect=str):
                metadata = prepare.prepare_raster("crop_cover", {"band": 1, "units": "class code"},
                                                   temp / "prepared", grid, np.ones((2, 2), dtype=bool), rules)
            with rasterio.open(metadata["path"]) as output:
                np.testing.assert_array_equal(output.read(1), np.full((2, 2), 30))
            with rasterio.open(metadata["auxiliary"]["crop_physical_mask"]["path"]) as output:
                physical = output.read(1)
                self.assertEqual(physical[0, 0], 1)
                self.assertEqual(physical[1, 1], 0)
            with rasterio.open(metadata["auxiliary"]["crop_unknown_mask"]["path"]) as output:
                unknown = output.read(1)
                self.assertEqual(unknown[0, 1], 1)
                self.assertEqual(unknown[1, 0], 1)
                self.assertEqual(unknown[1, 1], 0)

    def test_auxiliary_minority_masks_override_favourable_majority_cover(self):
        pilot = synthetic_pilot()
        pilot.rasters["crop_physical_mask"] = np.zeros((10, 10))
        pilot.rasters["crop_unknown_mask"] = np.zeros((10, 10))
        pilot.rasters["crop_physical_mask"][1, 1] = 1
        pilot.rasters["crop_unknown_mask"][2, 2] = 1
        result = pilot.evaluate("wind")
        self.assertTrue(result["excluded"][1, 1])
        self.assertFalse(result["selected"][1, 1])
        self.assertFalse(result["known"][2, 2])
        self.assertFalse(result["selected"][2, 2])
        self.assertTrue(result["selected"][5, 5])

    def test_preparation_preserves_south_up_solar_geography(self):
        # Original solar rows increase northwards. Prepared rows decrease
        # northwards; the northern source row must become the first output row.
        with tempfile.TemporaryDirectory(prefix="rez-raster-check-") as directory:
            temp = Path(directory)
            source_path = temp / "south-up.tif"
            original = np.array([[1, 2, 3], [4, 5, 6], [7, 8, 9]], dtype="float32")
            with rasterio.open(source_path, "w", driver="GTiff", width=3, height=3, count=1,
                               dtype="float32", crs=4326, transform=Affine(.1, 0, -81, 0, .1, 43),
                               nodata=np.nan) as source:
                source.write(original, 1)
            grid = {"height": 3, "width": 3, "crs": "EPSG:4326",
                    "transform": list(from_origin(-81, 43.3, .1, .1))[:6]}
            with patch.object(prepare, "validate_input", return_value=(source_path, "test-digest")), \
                 patch.object(prepare, "relative", side_effect=str):
                metadata = prepare.prepare_raster("solar", {"band": 1, "units": "kWh/m2/day"},
                                                   temp / "prepared", grid, np.ones((3, 3), dtype=bool))
            with rasterio.open(metadata["path"]) as output:
                np.testing.assert_array_equal(output.read(1), original[::-1])

    def test_preparation_does_not_fill_nodata_with_zero_resource(self):
        with tempfile.TemporaryDirectory(prefix="rez-raster-check-") as directory:
            temp = Path(directory)
            source_path = temp / "wind.tif"
            original = np.full((3, 3), 7., dtype="float32")
            original[1, 1] = -9999.
            transform = from_origin(500000, 4900000, 100, 100)
            with rasterio.open(source_path, "w", driver="GTiff", width=3, height=3, count=1,
                               dtype="float32", crs=26917, transform=transform,
                               nodata=-9999.) as source:
                source.write(original, 1)
            grid = {"height": 3, "width": 3, "crs": "EPSG:26917", "transform": list(transform)[:6]}
            with patch.object(prepare, "validate_input", return_value=(source_path, "test-digest")), \
                 patch.object(prepare, "relative", side_effect=str):
                metadata = prepare.prepare_raster("wind", {"band": 1, "units": "m/s"},
                                                   temp / "prepared", grid, np.ones((3, 3), dtype=bool))
            with rasterio.open(metadata["path"]) as output:
                self.assertTrue(np.isnan(output.read(1)[1, 1]))
                self.assertEqual(output.read(1)[0, 0], 7.)


if __name__ == "__main__":
    unittest.main()
