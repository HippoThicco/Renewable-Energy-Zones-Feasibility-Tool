"""Integration tests for the Southwestern Ontario 50 m Hybrid OSM + Official REZ pipeline."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import unittest

import numpy as np
import rasterio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/screening"))

from common import check_map_unchanged, sha256  # noqa: E402

SW_SCREEN_DIR = ROOT / "outputs/screening/2026-11-29-sw-ontario-osm-01"
SW_CLUST_DIR = ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-01"
SW_MANIFEST_PATH = ROOT / "data/screening/manifests/sw_ontario_2026-11-29.json"


class SouthwesternOntarioRezTests(unittest.TestCase):
    def test_acquisition_manifest_and_wd_osm_completeness(self):
        self.assertTrue(SW_MANIFEST_PATH.exists())
        manifest = json.loads(SW_MANIFEST_PATH.read_text(encoding="utf-8"))
        bnd = manifest["local_preparations"]["boundary"]
        self.assertEqual(bnd["municipality_count"], 105)
        self.assertAlmostEqual(bnd["land_area_km2"], 37974.1, delta=15.0)
        wd = manifest["external_acquisitions"]["osm_sw_ontario"]["wd_completeness_check"]
        self.assertGreaterEqual(wd["wd_buildings_ratio"], 0.95)
        self.assertGreaterEqual(wd["wd_occupied_ratio"], 0.95)
        self.assertGreaterEqual(wd["wd_local_roads_ratio"], 0.95)

    def test_50m_screening_domain_patch_thresholds_and_nonempty_outputs(self):
        run_meta = json.loads((SW_SCREEN_DIR / "run.json").read_text(encoding="utf-8"))
        self.assertFalse(run_meta.get("scoring_enabled", False))
        for tech, min_px in (("solar", 20), ("wind", 100)):
            cnt = run_meta["counts"][tech]
            self.assertGreater(cnt["retained_potential_km2"], 0.0, f"{tech} yielded 0 viable land")
            self.assertGreater(cnt["retained_contiguous_patches"], 0)
            with rasterio.open(SW_SCREEN_DIR / f"{tech}_patches.tif") as ds:
                patches = ds.read(1)
            uniq, sizes = np.unique(patches[patches > 0], return_counts=True)
            self.assertEqual(len(uniq), cnt["retained_contiguous_patches"])
            self.assertTrue(np.all(sizes >= min_px), f"{tech} contains patch below {min_px} px")

    def test_clustering_tables_zero_developed_building_and_unwilling_wind_overlap(self):
        meta = json.loads((SW_CLUST_DIR / "run.json").read_text(encoding="utf-8"))
        self.assertFalse(meta["scoring_enabled"])
        self.assertFalse(meta["ranking_enabled"])
        self.assertTrue((SW_CLUST_DIR / "REZ Screened Clustering.html").exists())
        self.assertTrue((SW_CLUST_DIR / "County Summary.csv").exists())
        self.assertTrue((SW_CLUST_DIR / "Shared Grid Corridors.csv").exists())

        for tech, min_km2 in (("solar", 0.05), ("wind", 0.25)):
            tbl = json.loads((SW_CLUST_DIR / tech / "location_table.json").read_text(encoding="utf-8"))
            clus = json.loads((SW_CLUST_DIR / tech / "clustering.json").read_text(encoding="utf-8"))
            self.assertGreater(len(tbl["rows"]), 0)
            for row in tbl["rows"]:
                self.assertEqual(float(row["lc_developed_fraction"]), 0.0)
                self.assertEqual(float(row["building_footprint_fraction"]), 0.0)
                if tech == "wind":
                    self.assertEqual(float(row["wind_unwilling_fraction"]), 0.0)
            total_two_stage_km2 = sum(float(s["area_km2"]) for s in clus["cluster_summaries"]["two_stage"])
            self.assertAlmostEqual(total_two_stage_km2, float(clus["diagnostics"]["candidate_area_km2"]), places=2)
            for s in clus["cluster_summaries"]["hdbscan"]:
                self.assertGreaterEqual(float(s["area_km2"]), min_km2 - 1e-9)
            if tech == "solar":
                self.assertGreaterEqual(int(clus["diagnostics"]["hdbscan_rez_count"]), 5)

    def test_main_map_embeds_all_sw_layers_and_preserves_historical_baseline(self):
        baseline = check_map_unchanged()
        self.assertTrue(baseline["unchanged"])

        html = (ROOT / "outputs/Ontario REZ Screening Map.html").read_text(encoding="utf-8")
        match = re.search(
            r'<script type="application/json" id="catalogue">(.*?)</script>',
            html,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match)
        catalogue = json.loads(match.group(1))
        by_id = {entry["id"]: entry for entry in catalogue["layers"]}

        for layer_id in (
            "sw_ontario_boundary",
            "sw_ontario_screen_solar",
            "sw_ontario_screen_wind",
            "sw_ontario_solar_hdbscan",
            "sw_ontario_wind_hdbscan",
            "sw_ontario_osm_hv_lines",
        ):
            self.assertIn(layer_id, by_id, f"Missing SW Ontario layer {layer_id}")
            entry = by_id[layer_id]
            if entry["type"] == "geojson":
                self.assertGreater(len(entry["geojson"]["features"]), 0)
            elif entry["type"] == "raster":
                self.assertTrue(entry["image"].startswith("data:image/png;base64,"))
                self.assertEqual(len(entry["bounds"]), 2)

        self.assertEqual(len(by_id["sw_ontario_wind_hdbscan"]["geojson"]["features"]), 6)
        for feat in by_id["sw_ontario_wind_hdbscan"]["geojson"]["features"]:
            self.assertGreaterEqual(float(feat["properties"]["area_km2"]), 0.25)
        self.assertEqual(len(by_id["sw_ontario_solar_hdbscan"]["geojson"]["features"]), 14)

        # Ensure Nov 25-28 map snapshot and existing baseline remain untouched
        orig_base = json.loads((ROOT / "data/screening/manifests/existing_map_baseline.json").read_text(encoding="utf-8"))
        self.assertIn("data/catalogue.json", orig_base)

    def test_wind_no550m_sensitivity_scenario_and_map_layers(self):
        scr_dir = ROOT / "outputs/screening/2026-11-29-sw-ontario-osm-02-wind-no550m"
        cl_dir = ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-02-wind-no550m"
        run_meta = json.loads((scr_dir / "run.json").read_text(encoding="utf-8"))
        wcnt = run_meta["counts"]["wind"]
        self.assertEqual(wcnt["retained_contiguous_patches"], 177)
        self.assertAlmostEqual(float(wcnt["retained_potential_km2"]), 94.46, delta=0.05)

        with rasterio.open(scr_dir / "wind_patches.tif") as ds:
            patches = ds.read(1)
        uniq, sizes = np.unique(patches[patches > 0], return_counts=True)
        self.assertEqual(len(uniq), 177)
        self.assertTrue(np.all(sizes >= 100))

        tbl = json.loads((cl_dir / "wind/location_table.json").read_text(encoding="utf-8"))
        clus = json.loads((cl_dir / "wind/clustering.json").read_text(encoding="utf-8"))
        self.assertGreater(len(tbl["rows"]), 0)
        for row in tbl["rows"]:
            self.assertEqual(float(row["lc_developed_fraction"]), 0.0)
            self.assertEqual(float(row["building_footprint_fraction"]), 0.0)
            self.assertEqual(float(row["wind_unwilling_fraction"]), 0.0)
        self.assertGreaterEqual(int(clus["diagnostics"]["hdbscan_rez_count"]), 5)
        self.assertTrue((cl_dir / "REZ Screened Clustering.html").exists())

        html = (ROOT / "outputs/Ontario REZ Screening Map.html").read_text(encoding="utf-8")
        match = re.search(r'<script type="application/json" id="catalogue">(.*?)</script>', html, flags=re.DOTALL)
        self.assertIsNotNone(match)
        catalogue = json.loads(match.group(1))
        self.assertEqual(len(catalogue["layers"]), 45)
        by_id = {entry["id"]: entry for entry in catalogue["layers"]}
        self.assertIn("sw_ontario_wind_no550m_hdbscan", by_id)
        self.assertGreater(len(by_id["sw_ontario_wind_no550m_hdbscan"]["geojson"]["features"]), 0)
        self.assertIn("sw_ontario_screen_wind_no550m", by_id)
        self.assertTrue(by_id["sw_ontario_screen_wind_no550m"]["image"].startswith("data:image/png;base64,"))

    def test_sw_data_sources_map_and_inventory_preserved_baseline(self):
        out_dir = ROOT / "outputs/screening/2026-11-29-sw-ontario-data-sources"
        html_path = out_dir / "SW Ontario Data Sources Map.html"
        csv_path = out_dir / "Data Sources Inventory.csv"
        json_path = out_dir / "Data Sources Inventory.json"
        self.assertTrue(html_path.is_file())
        self.assertTrue(csv_path.is_file())
        self.assertTrue(json_path.is_file())
        self.assertLess(html_path.stat().st_size, 25_000_000)

        inv = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(inv["plotted_layers_count"], 31)
        self.assertEqual(inv["total_inventory_rows"], 34)
        roles = {r["role_category"] for r in inv["rows"]}
        for expected in (
            "HARD_EXCLUSION_BOTH",
            "HARD_EXCLUSION_WIND",
            "HARD_EXCLUSION_SOLAR",
            "NON_EXCLUDING_REVIEW",
            "NON_EXCLUDING_CLUSTERING",
            "REFERENCE_OUTPUT",
        ):
            self.assertIn(expected, roles)

        baseline = check_map_unchanged()
        self.assertTrue(baseline["unchanged"])
        orig_base = json.loads((ROOT / "data/screening/manifests/existing_map_baseline.json").read_text(encoding="utf-8"))
        self.assertIn("data/catalogue.json", orig_base)


if __name__ == "__main__":
    unittest.main()
