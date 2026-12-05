"""Numerical and georeferencing checks for the screening source preparation."""
from pathlib import Path
import sys
import unittest

import numpy as np
from affine import Affine
from rasterio.crs import CRS
from rasterio.io import MemoryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "screening"))
from download_rasters import slope_degrees, source_window


class RasterPreparationTests(unittest.TestCase):
    def test_known_planar_slope(self):
        # A two-axis plane with dz/dx=.1, dz/dy=.2 has an exact analytic slope.
        rows, cols = np.indices((7, 9))
        elevation = 100 + cols * 30 * .1 + rows * 30 * .2
        result = slope_degrees(elevation, 30, 30)
        expected = np.degrees(np.arctan(np.hypot(.1, .2)))
        np.testing.assert_allclose(result[1:-1, 1:-1], expected, rtol=1e-6)
        self.assertTrue(np.isnan(result[[0, -1], :]).all())
        self.assertTrue(np.isnan(result[:, [0, -1]]).all())

    def test_unknown_elevation_does_not_become_flat_land(self):
        elevation = np.ones((7, 7)) * 100
        elevation[3, 3] = np.nan
        result = slope_degrees(elevation, 30, 30)
        self.assertTrue(np.isnan(result[3, 3]))
        self.assertTrue(np.isnan(result[2, 3]))
        self.assertTrue(np.isnan(result[3, 4]))
        self.assertEqual(result[1, 1], 0)

    def test_south_up_solar_source_window(self):
        # The original NRCan annual GHI source is south-up, unlike most rasters.
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=100, height=100, count=1,
                             dtype="float32", crs=CRS.from_epsg(4326),
                             transform=Affine(.1, 0, -85, 0, .1, 40)) as dataset:
                window = source_window(dataset, (-83, 42, -81, 44))
                self.assertEqual((window.col_off, window.row_off, window.width, window.height), (20, 20, 20, 20))

    def test_north_up_window_keeps_intersecting_edge_pixels(self):
        with MemoryFile() as memory:
            with memory.open(driver="GTiff", width=100, height=100, count=1,
                             dtype="float32", crs=CRS.from_epsg(4326),
                             transform=Affine(.1, 0, -85, 0, -.1, 50)) as dataset:
                window = source_window(dataset, (-83.05, 42.05, -81.05, 44.05))
                self.assertEqual((window.col_off, window.row_off, window.width, window.height), (19, 59, 21, 21))


if __name__ == "__main__":
    unittest.main()
