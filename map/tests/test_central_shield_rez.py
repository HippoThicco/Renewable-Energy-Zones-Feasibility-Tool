"""Integration tests for the Central Shield (Parry Sound - Pembroke - North Bay - Orillia)
50 m Hybrid OSM + Official REZ pipeline (both Strict 550 m and Wind No-550 m scenarios)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

import numpy as np
import rasterio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/screening"))

from common import check_map_unchanged  # noqa: E402

CS_MANIFEST_PATH = ROOT / "data/screening/manifests/central_shield_2026-11-29.json"
CS_SCREEN_01 = ROOT / "outputs/screening/2026-11-29-central-shield-osm-01"
CS_SCREEN_02 = ROOT / "outputs/screening/2026-11-29-central-shield-osm-02-wind-no550m"
CS_CLUST_01 = ROOT / "outputs/clustering/2026-11-29-central-shield-osm-01"
CS_CLUST_02 = ROOT / "outputs/clustering/2026-11-29-central-shield-osm-02-wind-no550m"


class CentralShieldRezTests(unittest.TestCase):
    def test_acquisition_manifest_and_huntsville_osm_completeness(self):
        self.assertTrue(CS_MANIFEST_PATH.exists())
        manifest = json.loads(CS_MANIFEST_PATH.read_text(encoding="utf-8"))
        bnd = manifest["local_preparations"]["boundary"]
        self.assertGreaterEqual(int(bnd["municipality_count"]), 75)
        self.assertAlmostEqual(float(bnd["land_area_km2"]), 42029.1, delta=100.0)
        hv = manifest["external_acquisitions"]["osm_central_shield"]["huntsville_completeness_check"]
        self.assertGreaterEqual(hv["hv_buildings_ratio"], 0.95)
        self.assertGreaterEqual(hv["hv_occupied_ratio"], 0.95)
        self.assertGreaterEqual(hv["hv_local_roads_ratio"], 0.95)

    def test_screening_patch_thresholds_for_strict_and_wind_no550m(self):
        for scr_dir in (CS_SCREEN_01, CS_SCREEN_02):
            run_meta = json.loads((scr_dir / "run.json").read_text(encoding="utf-8"))
            self.assertFalse(run_meta.get("scoring_enabled", False))
            for tech, min_px in (("solar", 20), ("wind", 100)):
                cnt = run_meta["counts"][tech]
                with rasterio.open(scr_dir / f"{tech}_patches.tif") as ds:
                    patches = ds.read(1)
                uniq, sizes = np.unique(patches[patches > 0], return_counts=True)
                self.assertEqual(len(uniq), cnt["retained_contiguous_patches"])
                if len(sizes):
                    self.assertTrue(np.all(sizes >= min_px), f"{scr_dir.name}/{tech} has patch < {min_px} px")

    def test_clustering_zero_developed_building_unwilling_overlap_and_preserved_baselines(self):
        baseline = check_map_unchanged()
        self.assertTrue(baseline["unchanged"])
        orig_base = json.loads((ROOT / "data/screening/manifests/existing_map_baseline.json").read_text(encoding="utf-8"))
        self.assertIn("data/catalogue.json", orig_base)

        for cl_dir in (CS_CLUST_01, CS_CLUST_02):
            meta = json.loads((cl_dir / "run.json").read_text(encoding="utf-8"))
            self.assertFalse(meta["scoring_enabled"])
            self.assertFalse(meta["ranking_enabled"])
            viewer_path = cl_dir / "REZ Screened Clustering.html"
            self.assertTrue(viewer_path.is_file())
            self.assertLess(viewer_path.stat().st_size, 25_000_000)
            self.assertTrue((cl_dir / "County Summary.csv").is_file())
            self.assertTrue((cl_dir / "Shared Grid Corridors.csv").is_file())

            for tech, min_km2 in (("solar", 0.05), ("wind", 0.25)):
                tbl = json.loads((cl_dir / tech / "location_table.json").read_text(encoding="utf-8"))
                clus = json.loads((cl_dir / tech / "clustering.json").read_text(encoding="utf-8"))
                for row in tbl["rows"]:
                    self.assertEqual(float(row["lc_developed_fraction"]), 0.0)
                    self.assertEqual(float(row["building_footprint_fraction"]), 0.0)
                    if tech == "wind":
                        self.assertEqual(float(row["wind_unwilling_fraction"]), 0.0)
                total_two = sum(float(s["area_km2"]) for s in clus["cluster_summaries"]["two_stage"])
                self.assertAlmostEqual(total_two, float(clus["diagnostics"]["candidate_area_km2"]), places=2)
                for s in clus["cluster_summaries"]["hdbscan"]:
                    self.assertGreaterEqual(float(s["area_km2"]), min_km2 - 1e-9)


if __name__ == "__main__":
    unittest.main()
