"""Independently audit a completed provincial siting run without changing it.

Reads bounded raster blocks and checks stored evidence/reason/profile/status
relationships without calling the production classifier or coordinator.
Only independent_verification.json is written inside the completed run.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import ExitStack
import io
import math
from pathlib import Path
import sys
import time

import numpy as np
from PIL import Image
from pyproj import Transformer
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, owned, read_json, relative, sha256, utc_now, write_json

PREPARED = ROOT / "data/screening/prepared/ontario_siting"
DEFAULT_RUN = ROOT / "outputs/screening/2026-11-25-ontario-siting-01"
WORLD_HALF = 20037508.342789244
PHYSICAL = {"built_up": "built_up", "buildings": "occupied_buildings", "water": "water"}
REVIEWS = {"specialty_crops": "specialty_crops", "agricultural_land_base": "agricultural_land_base",
           "protected": "protected", "wetlands": "wetlands", "streams": "streams", "ansi": "ansi",
           "natural_heritage": "natural_heritage", "airports": "airports", "crown": "crown",
           "reserve": "reserve", "clean_generation": "clean_generation", "wind_turbines": "wind_turbines",
           "hydro_lines": "property_row_review", "roads": "property_row_review", "hydro_sites": "property_row_review"}
SAMPLE_POINTS = [("Toronto city", -79.4, 43.7), ("Wellington rural", -80.4, 43.9),
                 ("Ottawa city", -75.7, 45.35), ("Timmins mixed cover", -81.3, 48.5),
                 ("Northern Ontario", -85, 54), ("Northwest", -93, 51.5), ("Far north", -88, 56),
                 ("Mapped water", -94.27733782441143, 50.99590572254558),
                 ("Mixed water cover", -94.40967121943333, 50.99773694973503),
                 ("Georgian Bay outside land boundary", -81, 44.9)]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def decode_ids(value, catalog):
    return [key for key, item in catalog.items() if int(value) & (1 << item["bit"])]


def retains_original_fields(original, display):
    """Allow additive display metadata while preserving every original value."""
    if isinstance(original, dict):
        return isinstance(display, dict) and all(key in display and retains_original_fields(value, display[key])
                                                 for key, value in original.items())
    if isinstance(original, list):
        return isinstance(display, list) and len(original) == len(display) and all(
            retains_original_fields(a, b) for a, b in zip(original, display))
    return original == display


def audit_inputs(output, run):
    files = {}

    def record(path, role, expected=None):
        path = Path(path)
        key = relative(path)
        if key not in files:
            check(path.is_file(), f"Missing audit input: {key}")
            files[key] = {"path": key, "sha256": sha256(path), "bytes": path.stat().st_size, "roles": []}
        files[key]["roles"].append(role)
        if expected:
            check(files[key]["sha256"] == expected, f"Recorded hash mismatch: {key}")
            files[key]["matched_recorded_sha256"] = True
        return files[key]

    record(output / "run.json", "completed analysis run")
    record(output / "matrix_applied.json", "exact applied specification", run["matrix_sha256"])
    for name, expected in run["files"].items():
        record(output / name, "immutable analytical output", expected)
    preparation = read_json(PREPARED / "preparation.json")
    record(PREPARED / "preparation.json", "prepared grid and crop provenance")
    record(PREPARED / "grid_integrity_audit.json", "independent native-source and complete-grid audit")
    check(read_json(PREPARED / "grid_integrity_audit.json")["status"] == "passed", "Prior grid audit did not pass")
    check(preparation["grid"] == run["grid"], "Run grid differs from prepared grid manifest")
    for item in preparation["files"].values():
        record(owned(item["path"]), "prepared grid/crop/boundary artifact", item["sha256"])
    crop, boundary, lookup = preparation["source_raster"], preparation["source_boundary"], preparation["source_lookup"]
    record(owned(crop["raster"]), "original numeric crop source", crop["sha256"])
    record(owned(crop["archive"]["file"]), "retained publisher crop archive", crop["archive"]["sha256"])
    record(owned(lookup["file"]), "publisher crop classification lookup", lookup["sha256"])
    record(owned(boundary["geojson"]), "adopted independent Ontario boundary", boundary["sha256"])
    if boundary.get("native_geometry"):
        item = boundary["native_geometry"]
        record(owned(item["path"]), "retained boundary native geometry", item["sha256"])
    vector_manifest = read_json(PREPARED / "vector_masks.json")
    record(PREPARED / "vector_masks.json", "vector preparation manifest")
    check(vector_manifest == run["vector_masks"], "Run vector-mask snapshot differs from current preparation")
    grid_hash = files[relative(PREPARED / "grid.json")]["sha256"]
    for name, item in run["vector_masks"]["layers"].items():
        if item.get("status") != "ok":
            continue
        check(item["grid_sha256"] == grid_hash, f"Vector grid provenance differs: {name}")
        check(item["algorithm"] == "touched_and_strict_interior_v2", f"Unexpected vector occupancy algorithm: {name}")
        record(owned(item["path"]), "prepared vector mask: " + name, item["sha256"])
        record(owned(item["source_path"]), "retained public vector source: " + name, item["source_sha256"])
        record(PREPARED / "vectors" / (name + ".json"), "vector preparation receipt: " + name)
        check(read_json(PREPARED / "vectors" / (name + ".json")) == item, f"Vector receipt differs: {name}")
        if item.get("listing_sha256"):
            record(ROOT / "data/public_sources/wco-september-2025.json", "dated WCO context join", item["listing_sha256"])
    for name in ["provincial_grid.py", "provincial_rules.py", "provincial_run.py", "provincial_export.py", "verify_provincial.py"]:
        record(ROOT / "tools/screening" / name, "current local code at verification time")
    check(files[relative(ROOT / "tools/screening/provincial_grid.py")]["sha256"] == preparation["generator_sha256"],
          "Prepared grid generator no longer matches its recorded revision")
    return files, preparation


def audit_rasters(output, run):
    counts = {t: np.zeros(4, dtype="int64") for t in ["wind", "solar"]}
    histograms = {t: np.zeros(len(run["profiles"][t]), dtype="int64") for t in counts}
    results, differences, inside_count, blocks = {}, 0, 0, 0
    with ExitStack() as stack:
        domain = stack.enter_context(rasterio.open(PREPARED / "ontario_mask.tif"))
        crop = stack.enter_context(rasterio.open(PREPARED / "crop_fractions.tif"))
        flags = stack.enter_context(rasterio.open(PREPARED / "crop_flags.tif"))
        vectors = {name: stack.enter_context(rasterio.open(owned(item["path"])))
                   for name, item in run["vector_masks"]["layers"].items() if item.get("status") == "ok"}
        datasets = {t: {kind: stack.enter_context(rasterio.open(output / f"{t}_{kind}.tif"))
                        for kind in ["status", "reasons", "profiles"]} for t in counts}
        for name, dataset in [("crop", crop), ("crop flags", flags), *vectors.items(),
                              *[(t + " " + k, ds) for t, values in datasets.items() for k, ds in values.items()]]:
            check(dataset.shape == domain.shape and dataset.transform == domain.transform and dataset.crs == domain.crs,
                  f"Misaligned raster: {name}")
        profile_status, profile_bits, reason_masks = {}, {}, {}
        for t in counts:
            catalog = run["reason_catalog"][t]
            profile_status[t] = np.array([p["status"] for p in run["profiles"][t]], dtype="uint8")
            profile_bits[t] = np.array([int(p.get("reason_bits", 0)) for p in run["profiles"][t]], dtype="uint64")
            for index, item in enumerate(run["profiles"][t]):
                check(item["reasons"] == decode_ids(profile_bits[t][index], catalog), f"Profile reason-name mismatch: {t}/{index}")
            check(run["classification_metadata"][t]["technology"] == t, "Technology metadata was not kept separate")
            for kind, dataset in datasets[t].items():
                check(dataset.tags().get("technology") == t, f"Wrong technology raster tag: {t}/{kind}")
            reason_masks[t] = {state: np.uint64(sum(1 << item["bit"] for item in catalog.values() if item["state"] == state))
                               for state in ["no", "unknown", "conditional"]}
        for _, window in domain.block_windows(1):
            blocks += 1
            inside = domain.read(1, window=window).astype(bool)
            inside_count += int(inside.sum())
            all_reasons = {}
            f, cf = crop.read(window=window), flags.read(window=window)
            complete = (np.nan_to_num(f[1]) >= 1 - 1e-6) & (cf[3] == 0)
            full = complete & (np.nan_to_num(f[3] + f[4]) >= 1 - 1e-6)
            expected = {"water": full & (f[3] > 0), "built_up": full & (f[4] > 0),
                        "physical_partial": ((cf[0] == 1) | (cf[1] == 1)) & ~full,
                        "crop_wetland": cf[2] == 1, "boundary_edge": domain.read(3, window=window).astype(bool)}
            for name, ds in vectors.items():
                value = ds.read(window=window)
                touched, interior = value[0] > 0, value[1] > 0
                if name in PHYSICAL:
                    key = PHYSICAL[name]
                    expected[key] = expected.get(key, False) | interior
                    expected["physical_partial"] |= touched & ~interior
                elif name in REVIEWS:
                    key = REVIEWS[name]
                    expected[key] = expected.get(key, False) | touched
                elif name == "municipal":
                    expected["wco_direct_listing"] = touched
            for t in counts:
                status, reasons, profiles = [datasets[t][k].read(1, window=window) for k in ["status", "reasons", "profiles"]]
                check(np.all(status[~inside] == 0) and np.all(reasons[~inside] == 0) and np.all(profiles[~inside] == 0),
                      f"Outside-domain result present: {t}/{window}")
                check(np.all((status[inside] >= 1) & (status[inside] <= 3)), f"Invalid in-domain status: {t}")
                check(int(profiles.max()) < len(profile_status[t]), f"Profile ID outside dictionary: {t}")
                check(np.array_equal(status, profile_status[t][profiles]), f"Profile/status mismatch: {t}")
                check(np.array_equal(reasons, profile_bits[t][profiles]), f"Profile/64-bit reason mismatch: {t}")
                has_no = (reasons & reason_masks[t]["no"]) != 0
                has_review = (reasons & (reason_masks[t]["unknown"] | reason_masks[t]["conditional"])) != 0
                expected_status = np.where(~inside, 0, np.where(has_no, 1, np.where(has_review, 2, 3)))
                check(np.array_equal(status, expected_status), f"Reason precedence mismatch: {t}")
                catalog = run["reason_catalog"][t]
                for key in run["classification_metadata"][t]["required_checks"]:
                    # This completed run explicitly leaves all required checks unresolved.
                    check(run["required_checks_resolved"].get(key, False) is False, f"Unexpected resolved check: {key}")
                    bit = np.uint64(1 << catalog["missing_" + key]["bit"])
                    check(np.all((reasons[inside] & bit) != 0), f"Unresolved check was dropped: {t}/{key}")
                check(not np.any(status[inside] == 3), f"Unknown coverage incorrectly passed: {t}")
                for key, selected in expected.items():
                    selected = np.asarray(selected) & inside
                    if key == "wco_direct_listing" and t == "solar":
                        selected = np.zeros(inside.shape, dtype=bool)
                    actual = (reasons & np.uint64(1 << catalog[key]["bit"])) != 0
                    check(np.array_equal(selected, actual), f"Prepared evidence/reason mismatch: {t}/{key}/{window}")
                counts[t] += np.bincount(status.ravel(), minlength=4)
                histograms[t] += np.bincount(profiles.ravel(), minlength=len(histograms[t]))
                all_reasons[t] = reasons
            differences += int(np.count_nonzero(all_reasons["wind"] != all_reasons["solar"]))
            if blocks % 100 == 0:
                print(f"Verified {blocks} provincial raster blocks", flush=True)
        samples = []
        to_grid = Transformer.from_crs(4326, domain.crs, always_xy=True)
        to_wgs = Transformer.from_crs(domain.crs, 4326, always_xy=True)
        for label, longitude, latitude in SAMPLE_POINTS:
            x, y = to_grid.transform(longitude, latitude)
            row, col = domain.index(x, y)
            window = Window(col, row, 1, 1)
            record = {"label": label, "longitude": longitude, "latitude": latitude, "row": row, "col": col,
                      "cell_centre_wgs84": list(to_wgs.transform(*domain.xy(row, col))),
                      "inside_domain": bool(domain.read(1, window=window)[0, 0]), "technologies": {}}
            fraction = crop.read(window=window)[:, 0, 0]
            record["crop_fractions"] = {name: (float(v) if np.isfinite(v) else None) for name, v in zip(crop.descriptions, fraction)}
            for t in counts:
                values = {k: int(ds.read(1, window=window)[0, 0]) for k, ds in datasets[t].items()}
                values["reason_bits"] = str(values.pop("reasons"))
                values["reason_ids"] = decode_ids(int(values["reason_bits"]), run["reason_catalog"][t])
                record["technologies"][t] = values
            samples.append(record)
    for t in counts:
        actual = {str(i): int(counts[t][i]) for i in [1, 2, 3]}
        check(actual == run["cell_counts"][t], f"Recorded status totals differ: {t}")
        check(sum(actual.values()) == inside_count, f"Status totals do not cover Ontario: {t}")
        reasons_by_status = {str(i): {} for i in [1, 2, 3]}
        for key, item in run["reason_catalog"][t].items():
            selected = (profile_bits[t] & np.uint64(1 << item["bit"])) != 0
            for status in [1, 2, 3]:
                reasons_by_status[str(status)][key] = int(histograms[t][selected & (profile_status[t] == status)].sum())
        results[t] = {"status_counts": actual, "outside_cells": int(counts[t][0]),
                      "profile_dictionary_count": len(histograms[t]), "observed_profile_count": int(np.count_nonzero(histograms[t])),
                      "reason_counts_by_status": reasons_by_status}
    return {"checked_blocks": blocks, "checked_cells_per_technology": int(sum(counts["wind"])),
            "ontario_cells": inside_count, "technology_reason_difference_cells": differences,
            "technology_results": results, "samples": samples}


def audit_display(output, run):
    receipt = read_json(output / "display_export.json")
    check(receipt["run_sha256"] == sha256(output / "run.json"), "Display refers to a different run")
    for name, expected in receipt["files"].items():
        check(sha256(output / name) == expected, f"Display hash mismatch: {name}")
    bundle = read_json(output / "map_bundle.json")
    check(bundle["profiles"] == run["profiles"] and retains_original_fields(run["reason_catalog"], bundle["reasonCatalog"]),
          "Display dictionary/catalog differs from original run")
    check(bundle["maxNativeZoom"] == 9 and bundle["tileSize"] == 256, "Unexpected display sampling layout")
    zoom, size = 9, 256
    span = 2 * WORLD_HALF / (2**zoom)
    wgs_to_mercator = Transformer.from_crs(4326, 3857, always_xy=True)
    tile_keys = set()
    for _, lon, lat in SAMPLE_POINTS:
        x, y = wgs_to_mercator.transform(lon, lat)
        tile_keys.add((math.floor((x + WORLD_HALF) / span), math.floor((WORLD_HALF - y) / span)))
    report = {}
    for t in ["wind", "solar"]:
        checked = []
        with rasterio.open(output / f"{t}_profiles.tif") as source:
            left, bottom, right, top = transform_bounds(source.crs, 3857, *source.bounds, densify_pts=41)
            x0, x1 = max(0, math.floor((left + WORLD_HALF) / span)), min(2**zoom - 1, math.floor((right + WORLD_HALF) / span))
            y0, y1 = max(0, math.floor((WORLD_HALF - top) / span)), min(2**zoom - 1, math.floor((WORLD_HALF - bottom) / span))
            transform = from_origin(-WORLD_HALF + x0 * span, WORLD_HALF - y0 * span, span / size, span / size)
            with WarpedVRT(source, crs=3857, transform=transform, width=(x1 - x0 + 1) * size,
                           height=(y1 - y0 + 1) * size, resampling=Resampling.nearest, nodata=0,
                           warp_mem_limit=64) as warped:
                for x, y in sorted(tile_keys):
                    key = f"{zoom}/{x}/{y}"
                    check(key in bundle["tiles"][t], f"Missing display tile: {t}/{key}")
                    rgba = np.asarray(Image.open(io.BytesIO(base64.b64decode(bundle["tiles"][t][key]))))
                    check(rgba.shape == (size, size, 4), f"Unexpected PNG shape: {t}/{key}")
                    rgb = rgba.astype("uint32")
                    decoded = (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]
                    expected = warped.read(1, window=Window((x - x0) * size, (y - y0) * size, size, size))
                    check(np.array_equal(decoded, expected), f"Display/native nearest-neighbour profile mismatch: {t}/{key}")
                    check(np.array_equal(rgba[..., 3], np.where(expected > 0, 255, 0)), f"Display alpha mismatch: {t}/{key}")
                    checked.append({"key": key, "pixels_verified": size * size, "unique_profiles": int(len(np.unique(decoded)))})
        report[t] = {"tiles_checked": checked, "pixels_verified": sum(v["pixels_verified"] for v in checked),
                     "full_tile_count": len(bundle["tiles"][t])}
    return {"status": "passed", "zoom": zoom, "comparison": "Full sampled PNG tiles decoded from RGB and compared with nearest-neighbour WarpedVRT reads of original profile GeoTIFFs", "technologies": report,
            "display_receipt": {"path": relative(output / "display_export.json"), "sha256": sha256(output / "display_export.json")},
            "bundle": {"path": relative(output / "map_bundle.json"), "sha256": sha256(output / "map_bundle.json")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=DEFAULT_RUN)
    args = parser.parse_args()
    output = args.run.resolve()
    check(output.is_relative_to((ROOT / "outputs/screening").resolve()), "Run must be a project screening output")
    started = time.monotonic()
    run = read_json(output / "run.json")
    check(run["scoring_enabled"] is False and run["ranking_enabled"] is False and run["public_sources_only"] is True,
          "Run does not have the intended public unranked scope")
    files, preparation = audit_inputs(output, run)
    rasters = audit_rasters(output, run)
    display = audit_display(output, run)
    # Rehash after reading: no output, source or current code used by this audit changed.
    for item in files.values():
        check(sha256(owned(item["path"])) == item["sha256"], "Input changed during audit: " + item["path"])
    result = {"schema_version": 1, "status": "passed", "verified_utc": utc_now(), "run_created_utc": run["created_utc"],
              "run_id": run["run_id"], "runtime_seconds": round(time.monotonic() - started, 2),
              "scope": "Independent blockwise integrity, evidence/reason/status consistency, and sampled display export verification; no legal or site-feasibility certification",
              "current_code_hash_note": "Current local code hashes captured at verification time. They are not a signed historical assertion of the exact code executed when run.json was created.",
              "input_hash_manifest": list(files.values()), "unchanged_after_verification": True,
              "raster_checks": rasters, "display_checks": display,
              "checks_passed": ["All recorded source/prepared/output hashes matched", "Rasters aligned with adopted province grid",
                                "Every status/profile/reason cell matched the profile dictionary", "Outside-domain cells have zero status/reasons/profile",
                                "All required unresolved checks retain their unknown reasons, including underneath exclusions",
                                "Exclusion precedence and uncertain/pass states independently reproduced from reason states",
                                "Prepared physical/review masks agree with stored reason bits", "Wind and solar metadata/catalogues remain separate",
                                "Per-status counts match run.json and cover every adopted Ontario cell", "Zoom-9 RGB tiles reproduce original nearest categorical profiles"]}
    write_json(output / "independent_verification.json", result)
    print(f"Verified {rasters['ontario_cells']:,} Ontario cells per technology; {rasters['technology_reason_difference_cells']:,} cells have different wind/solar reasons", flush=True)
    print("Independent verification:", relative(output / "independent_verification.json"), flush=True)


if __name__ == "__main__":
    main()
