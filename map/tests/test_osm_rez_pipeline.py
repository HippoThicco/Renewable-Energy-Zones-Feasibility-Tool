"""Unit and integration checks for the Hybrid OSM + HDBSCAN + Connected Ward pipeline."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".clustering_dependencies"))
sys.path.insert(0, str(ROOT / "tools/screening"))
sys.path.insert(0, str(ROOT / "tools/clustering"))

from common import check_map_unchanged  # noqa: E402
from run_osm_reviewed_pilot import parse_hstore  # noqa: E402
from run_osm_screened_clustering import patch_level_hdbscan  # noqa: E402


class OsmPipelineUnitTests(unittest.TestCase):
    def test_parse_hstore_extracts_power_and_railway_tags(self):
        raw = '"power"=>"substation","voltage"=>"230000;115000","operator"=>"Hydro One"'
        parsed = parse_hstore(raw)
        self.assertEqual(parsed["power"], "substation")
        self.assertEqual(parsed["voltage"], "230000;115000")
        self.assertEqual(parse_hstore(None), {})
        self.assertEqual(parse_hstore(""), {})

    def test_patch_coherent_hdbscan_keeps_contiguous_patches_intact_and_isolates_outlier(self):
        coords = [
            (0.0, 0.0), (0.6, 0.2), (0.3, 0.5), (0.5, 0.6),
            (60.0, 60.0), (60.5, 60.2), (60.2, 60.6), (60.6, 60.5),
            (220.0, 5.0), (5.0, 230.0),
        ]
        rows, comp_list, weights, feats = [], [], [], []
        for patch_id, (x_km, y_km) in enumerate(coords):
            for sub in range(2):
                rows.append({"easting_m": (x_km + sub * 0.1) * 1000.0, "northing_m": y_km * 1000.0})
                comp_list.append(patch_id)
                weights.append(0.25)
                feats.append([1.0 if patch_id < 4 else (5.0 if patch_id < 8 else 15.0 + patch_id)])

        components = np.array(comp_list, dtype=int)
        x_feat = np.array(feats, dtype=float)
        w_arr = np.array(weights, dtype=float)

        labels, diag = patch_level_hdbscan(rows, x_feat, w_arr, components, alpha=0.35)
        self.assertEqual(len(labels), 20)
        for p in range(10):
            self.assertEqual(len(set(labels[components == p].tolist())), 1)
        self.assertEqual(labels[components == 8][0], 0)
        self.assertEqual(labels[components == 9][0], 0)
        self.assertGreater(labels[components == 0][0], 0)
        self.assertGreater(labels[components == 4][0], 0)
        self.assertNotEqual(labels[components == 0][0], labels[components == 4][0])
        self.assertEqual(diag["outlier_patch_count"], 2)

    def test_saved_osm_runs_have_zero_urban_or_building_overlap_and_preserve_main_map(self):
        for run_name in (
            "2026-11-28-huntsville-osm-01",
            "2026-11-28-wellington-dufferin-osm-01",
            "2026-11-28-huntsville-osm-02",
            "2026-11-28-wellington-dufferin-osm-02",
        ):
            run_dir = ROOT / "outputs/clustering" / run_name
            meta = json.loads((run_dir / "run.json").read_text())
            self.assertIn("unchanged", meta["map_protection"])
            self.assertTrue((run_dir / "REZ Screened Clustering.html").exists())
            for tech in ("solar", "wind"):
                tbl = json.loads((run_dir / tech / "location_table.json").read_text())
                for row in tbl["rows"]:
                    self.assertEqual(float(row["lc_developed_fraction"]), 0.0)
                    self.assertEqual(float(row["building_footprint_fraction"]), 0.0)
                    self.assertEqual(float(row["built_up_fraction"]), 0.0)
                    self.assertEqual(float(row["road_length_km"]), 0.0)

    def test_main_map_embeds_all_osm_layers_and_matches_active_baseline(self):
        baseline = check_map_unchanged()
        self.assertTrue(baseline["unchanged"])
        html_path = ROOT / "outputs/Ontario REZ Screening Map.html"
        self.assertTrue(html_path.exists())
        html = html_path.read_text(encoding="utf-8")
        match = re.search(
            r'<script type="application/json" id="catalogue">(.*?)</script>',
            html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match, "Embedded #catalogue JSON must exist in main map HTML")
        catalogue = json.loads(match.group(1))
        by_id = {entry["id"]: entry for entry in catalogue["layers"]}
        expected_new = [
            "osm_pilot_windows",
            "osm_solar_hdbscan",
            "osm_solar_ward",
            "osm_wind_rez",
            "osm_screen_wd_solar",
            "osm_screen_wd_wind",
            "osm_screen_hv_solar",
            "osm_occupied_landuse",
            "statcan_pop_centres",
            "osm_power_lines",
            "osm_power_substations",
        ]
        for layer_id in expected_new:
            self.assertIn(layer_id, by_id, f"Missing layer {layer_id} in embedded map catalogue")
            entry = by_id[layer_id]
            if entry["type"] == "geojson":
                self.assertGreater(len(entry["geojson"]["features"]), 0, f"Empty GeoJSON in {layer_id}")
            elif entry["type"] == "raster":
                self.assertTrue(entry["image"].startswith("data:image/png;base64,"), f"Missing PNG data URL in {layer_id}")
                self.assertEqual(len(entry["bounds"]), 2)


if __name__ == "__main__":
    unittest.main()
