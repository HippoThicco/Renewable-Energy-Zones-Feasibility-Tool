import importlib.util
from pathlib import Path
import tempfile
import unittest

import geopandas as gpd
import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely.geometry import box

MODULE = Path(__file__).resolve().parents[1] / "tools/screening/provincial_grid.py"
SPEC = importlib.util.spec_from_file_location("provincial_grid", MODULE)
grid = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(grid)


class ProvincialEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rez-province-tests-")
        self.root = Path(self.temp.name)
        self.known = grid.class_known_table({10: "Cloud", 20: "Water", 34: "Urban",
                                           35: "Greenhouse", 80: "Wetland", 85: "Peatland", 122: "Pasture"})

    def tearDown(self):
        self.temp.cleanup()

    def source(self, values, transform=None):
        path = self.root / "native.tif"
        with rasterio.open(path, "w", driver="GTiff", count=1, dtype="uint8",
                           width=values.shape[1], height=values.shape[0], crs="EPSG:10820",
                           transform=transform or from_origin(0, 300, 30, 30)) as dst:
            dst.write(values, 1)
        return path

    def summary(self, values, target=None, shape=(1, 1), source_transform=None):
        path = self.source(values, source_transform)
        with rasterio.open(path) as src:
            return grid.summarize_tile(src, target or from_origin(0, 300, 250, 250), shape,
                                       src.crs, self.known)

    def test_grid_outward_alignment_preserves_complete_boundary_extent(self):
        result = grid.aligned_grid((-101, -260, 799, 530), 250)
        self.assertEqual(result["bounds"], [-250, -500, 1000, 750])
        self.assertEqual((result["width"], result["height"]), (5, 5))
        self.assertEqual(result["transform"] * (5, 5), (1000, -500))

    def test_minority_water_and_occupied_preserved_with_fraction(self):
        values = np.full((10, 10), 122, dtype="uint8")
        values[7, 7] = 20  # One complete original30m pixel, not a majority.
        values[0, 0] = 35
        fractions, flags = self.summary(values)
        self.assertAlmostEqual(float(fractions[3, 0, 0]), 900 / 62500, places=6)
        self.assertAlmostEqual(float(fractions[4, 0, 0]), 900 / 62500, places=6)
        np.testing.assert_array_equal(flags[:, 0, 0], [1, 1, 0, 0])

    def test_tiny_source_pixel_overlap_preserved_in_any_flag(self):
        values = np.full((10, 10), 122, dtype="uint8")
        values[8, 8] = 20  # Only10m x10m lies in this250m cell.
        fractions, flags = self.summary(values)
        self.assertAlmostEqual(float(fractions[3, 0, 0]), 100 / 62500, places=6)
        self.assertEqual(flags[0, 0, 0], 1)

    def test_outside_source_is_unknown_not_no_features(self):
        fractions, flags = self.summary(np.full((10, 10), 122, dtype="uint8"),
                                        target=from_origin(1000, 1300, 250, 250))
        np.testing.assert_array_equal(fractions[:, 0, 0], [0, 0, 1, 0, 0, 0])
        np.testing.assert_array_equal(flags[:, 0, 0], [0, 0, 0, 1])

    def test_partial_source_coverage_uses_full_cell_denominator(self):
        values = np.full((4, 4), 122, dtype="uint8")
        fractions, flags = self.summary(values, source_transform=from_origin(0, 300, 30, 30))
        expected = 120 * 120 / (250 * 250)
        self.assertAlmostEqual(float(fractions[0, 0, 0]), expected, places=6)
        self.assertAlmostEqual(float(fractions[1, 0, 0]), expected, places=6)
        self.assertAlmostEqual(float(fractions[2, 0, 0]), 1 - expected, places=6)
        self.assertEqual(flags[3, 0, 0], 1)

    def test_zero_cloud_unlisted_are_unknown(self):
        values = np.full((10, 10), 122, dtype="uint8")
        values[0, :3] = [0, 10, 255]
        fractions, flags = self.summary(values)
        self.assertAlmostEqual(float(fractions[2, 0, 0]), 3 * 900 / 62500, places=6)
        self.assertEqual(flags[3, 0, 0], 1)

    def test_wetland_is_separate_from_physical_avoidance(self):
        values = np.full((10, 10), 80, dtype="uint8")
        values[0, 0] = 85
        fractions, flags = self.summary(values)
        np.testing.assert_array_equal(fractions[:, 0, 0], [1, 1, 0, 0, 0, 1])
        np.testing.assert_array_equal(flags[:, 0, 0], [0, 0, 1, 0])

    def test_reprojection_preserves_numeric_source_cover(self):
        path = self.source(np.full((100, 100), 20, dtype="uint8"),
                           from_origin(1000000, 600000, 30, 30))
        x, y = Transformer.from_crs(10820, 3978, always_xy=True).transform(1001500, 598500)
        with rasterio.open(path) as src:
            fractions, flags = grid.summarize_tile(src, from_origin(x - 125, y + 125, 250, 250),
                                                    (1, 1), "EPSG:3978", self.known)
        np.testing.assert_allclose(fractions[:, 0, 0], [1, 1, 0, 1, 0, 0], atol=1e-6)
        np.testing.assert_array_equal(flags[:, 0, 0], [1, 0, 0, 0])

    def test_boundary_holes_outside_and_mixed_edges_remain_distinct(self):
        geometry = box(50, 50, 950, 950).difference(box(300, 300, 700, 700))
        frame = gpd.GeoDataFrame({"geometry": [geometry]}, crs="EPSG:10820")
        definition = grid.aligned_grid((0, 0, 1000, 1000))
        path = self.root / "mask.tif"
        grid.write_ontario_mask(path, frame, definition, frame.crs)
        with rasterio.open(path) as src:
            values = src.read()
            self.assertEqual(src.crs.to_epsg(), 10820)
            self.assertEqual(src.transform, definition["transform"])
            self.assertEqual(values[0, 0, 0], 1)
            self.assertEqual(values[2, 0, 0], 1)
            self.assertEqual(values[1, 1, 1], 0)  # Centre lies in the hole.
            self.assertEqual(values[0, 1, 1], 1)  # A minority reaches Ontario land.

    def test_boundary_grid_line_and_corner_contacts_are_conservative(self):
        transform = from_origin(0, 1000, 250, 250)
        boundary = box(250, 250, 750, 750).boundary
        result = grid.conservative_boundary_mask([boundary], (4, 4), transform)
        # All16closed cells touch this ring, including its exterior corners.
        np.testing.assert_array_equal(result, np.ones((4, 4), dtype="uint8"))

    def test_native_area_summary_has_no_tile_seams(self):
        generator = np.random.default_rng(8)
        values = generator.choice(np.array([20, 34, 80, 122, 0], dtype="uint8"), size=(100, 100))
        path = self.source(values, from_origin(0, 3000, 30, 30))
        transform = from_origin(0, 3000, 250, 250)
        with rasterio.open(path) as src:
            whole, flags = grid.summarize_tile(src, transform, (12, 12), src.crs, self.known)
            tiled, tiled_flags = np.zeros_like(whole), np.zeros_like(flags)
            for row in [0, 6]:
                for col in [0, 6]:
                    tile_transform = from_origin(col * 250, 3000 - row * 250, 250, 250)
                    f, b = grid.summarize_tile(src, tile_transform, (6, 6), src.crs, self.known)
                    tiled[:, row:row + 6, col:col + 6] = f
                    tiled_flags[:, row:row + 6, col:col + 6] = b
        np.testing.assert_allclose(tiled, whole, atol=1e-7)
        np.testing.assert_array_equal(tiled_flags, flags)


if __name__ == "__main__":
    unittest.main()
