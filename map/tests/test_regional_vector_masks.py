"""Check buffer halos, block seams, and conservative footprint occupancy."""
import unittest
import tempfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pyogrio
from rasterio.transform import from_origin
from shapely.geometry import Point, LineString, box

from tools.screening.regional_vector_masks import expanded_source_bbox, geometry_mask, physical_roads, source_query_pages


class RegionalVectorMasksTests(unittest.TestCase):
    def test_expanded_query_includes_features_outside_tile_with_buffer(self):
        result = expanded_source_bbox((0, 0, 1000, 1000), "EPSG:3347", "EPSG:3347", 550)
        self.assertLess(result[0], -550)
        self.assertGreater(result[2], 1550)
        touched, _ = geometry_mask([Point(-100, 500)], (4, 4), from_origin(0, 1000, 250, 250), 550)
        self.assertTrue(touched[:, 0].any())

    def test_buffer_tile_seams_equal_unsplit_result(self):
        geoms = [Point(990, 500), box(200, 300, 600, 550)]
        whole, _ = geometry_mask(geoms, (4, 8), from_origin(0, 1000, 250, 250), 550)
        left, _ = geometry_mask(geoms, (4, 4), from_origin(0, 1000, 250, 250), 550)
        right, _ = geometry_mask(geoms, (4, 4), from_origin(1000, 1000, 250, 250), 550)
        np.testing.assert_array_equal(whole, np.hstack([left, right]))

    def test_isolated_building_is_not_whole_cell_occupation(self):
        touched, interior = geometry_mask([box(20, 20, 40, 40)], (1, 1), from_origin(0, 250, 250, 250), interior=True)
        self.assertEqual(int(touched[0, 0]), 1)
        self.assertEqual(int(interior[0, 0]), 0)
        _, full = geometry_mask([box(-1, -1, 251, 251)], (1, 1), from_origin(0, 250, 250, 250), interior=True)
        self.assertEqual(int(full[0, 0]), 1)

    def test_ferry_virtual_and_unknown_not_physical_road(self):
        np.testing.assert_array_equal(physical_roads(["ROAD ELEMENT", "VIRTUAL ROAD", "FERRY CONNECTION", None, ""]),
                                      [True, False, False, False, False])

    def test_native_bbox_pagination_retains_tail_without_duplicates(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "features.gpkg"
            frame = gpd.GeoDataFrame(geometry=[Point(i, 1) for i in range(12)], crs="EPSG:3347")
            pyogrio.write_dataframe(frame, path, layer="features", driver="GPKG")
            pages = list(source_query_pages({"path": path, "layer": "features"}, (2.5, 0, 9.5, 2), 3))
            self.assertEqual([len(p) for p in pages], [3, 3, 1])
            self.assertEqual(sorted(int(g.x) for p in pages for g in p.geometry), list(range(3, 10)))

    def test_filegdb_attribute_filter_keeps_its_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "roads.gdb"
            frame = gpd.GeoDataFrame({"ROAD_ELEMENT_TYPE": ["ROAD ELEMENT", "VIRTUAL ROAD", "ROAD ELEMENT"]},
                geometry=[LineString([(i, 1), (i+.5, 1)]) for i in range(3)], crs="EPSG:4269")
            pyogrio.write_dataframe(frame, path, layer="roads", driver="OpenFileGDB")
            pages = list(source_query_pages({"path": path, "layer": "roads", "where": "ROAD_ELEMENT_TYPE = 'ROAD ELEMENT'",
                "filter_columns": ["ROAD_ELEMENT_TYPE"]}, (-1, 0, 4, 2), 1))
            self.assertEqual(sum(len(p) for p in pages), 2)
            self.assertTrue(all(set(p.ROAD_ELEMENT_TYPE) == {"ROAD ELEMENT"} for p in pages))


if __name__ == "__main__":
    unittest.main()
