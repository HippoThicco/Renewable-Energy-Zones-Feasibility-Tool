"""Independently verify saved regional results, sources and every native PNG.

Does not call the production classifier or mask assembler. The only written
file is independent_verification.json in the selected completed regional run.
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
import pyogrio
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
DEFAULT_RUN = ROOT / "outputs/screening/2026-11-25-ontario-siting-02"
WORLD_HALF = 20037508.342789244


def check(value, message):
    if not value:
        raise ValueError(message)


def decode(bits, catalog):
    return [key for key, entry in catalog.items() if int(bits) & (1 << entry["bit"])]


def contains_original(original, display):
    if isinstance(original, dict):
        return isinstance(display, dict) and all(k in display and contains_original(v, display[k]) for k, v in original.items())
    if isinstance(original, list):
        return isinstance(display, list) and len(original) == len(display) and all(contains_original(a, b) for a, b in zip(original, display))
    return original == display


def audit_inputs(output, run):
    files, expanded = {}, set()

    def record(path, role, expected=None):
        path = owned(path)
        key = relative(path)
        check(path.is_file(), "Missing audit source: " + key)
        if key not in files:
            files[key] = {"path": key, "bytes": path.stat().st_size, "sha256": sha256(path), "roles": []}
            if len(files) % 100 == 0:
                print(f"Hashed {len(files)} source/preparation files", flush=True)
        if role not in files[key]["roles"]:
            files[key]["roles"].append(role)
        if expected:
            check(files[key]["sha256"] == expected, "Recorded hash mismatch: " + key)
            files[key]["matches_recorded_sha256"] = True
        return files[key]

    def walk(value, role):
        if isinstance(value, list):
            for item in value:
                walk(item, role)
        elif isinstance(value, dict):
            for path_key, hash_key in (("path", "sha256"), ("data_path", "sha256"), ("geojson", "sha256"),
                    ("file", "sha256"), ("raster", "sha256"), ("source_path", "source_sha256"),
                    ("source_archive", "source_archive_sha256"), ("archive", "archive_sha256"),
                    ("native_files_manifest", "native_files_manifest_sha256"),
                    ("prepared_index", "prepared_index_sha256")):
                path, expected = value.get(path_key), value.get(hash_key)
                if isinstance(path, str) and isinstance(expected, str) and len(expected) == 64:
                    record(path, role, expected)
                    if path_key == "native_files_manifest" and path not in expanded:
                        expanded.add(path)
                        walk(read_json(owned(path)), role + " native members")
            for child in value.values():
                if isinstance(child, (dict, list)):
                    walk(child, role)

    record(output / "run.json", "completed regional analysis")
    record(output / "matrix_applied.json", "applied matrix", run["matrix_sha256"])
    for name, expected in run["files"].items():
        record(output / name, "saved analytical output", expected)
    for path, expected in run["input_files"].items():
        record(path, "analysis input raster", expected)
    for key in ("vector_masks", "regional_vectors", "landcover"):
        walk(run[key], "recorded " + key)
    walk(run.get("code_snapshots", {}), "run-time retained code snapshot")
    for name in ("regional_sources_applied.json", "landcover_applied.json"):
        if (output / name).exists():
            record(output / name, "saved source-manifest snapshot")
    for key in ("regional_vectors",):
        for name, item in run[key]["layers"].items():
            if item.get("status") == "ok" and item.get("path"):
                receipt = owned(item["path"]).with_suffix(".json")
                record(receipt, "prepared native mask receipt: " + name)
                check(read_json(receipt) == item, "Prepared receipt differs: " + name)
    preparation = read_json(PREPARED / "preparation.json")
    record(PREPARED / "preparation.json", "original grid preparation")
    check(preparation["grid"] == run["grid"], "Analysis grid differs from original preparation")
    walk(preparation, "grid/crop/boundary sources")
    adoption = read_json(output / "matrix_applied.json")["municipalities_policy"]["adopted_list_exclusion"]
    record(adoption["source_path"], "user-adopted dated municipal listing", adoption["source_sha256"])
    check(run["vector_masks"]["layers"]["municipal"]["listing_sha256"] == adoption["source_sha256"], "Municipal join/listing mismatch")
    # These companion manifests include original ZIPs, raw query pages,
    # provider records and native FGDB members beyond the analytical subset.
    for name in ("additional_sources.json", "additional_buildings.json", "additional_landcover.json"):
        path = ROOT / "data/screening/manifests" / name
        record(path, "current acquisition integrity record")
        walk(read_json(path), "public acquisition " + name)
    for path in (ROOT / "data/screening/manifests").glob("*crown*.json"):
        record(path, "current Crown source/policy integrity record")
        walk(read_json(path), "public Crown policy acquisition")
    for name in ("regional_rules.py", "regional_run.py", "regional_vector_masks.py", "additional_landcover.py", "verify_regional.py"):
        record(ROOT / "tools/screening" / name, "current code at verification time")
    return files


def audit_rasters(output, run):
    counts = {t: np.zeros(4, "int64") for t in ("wind", "solar")}
    histograms = {t: np.zeros(len(run["profiles"][t]), "int64") for t in counts}
    sample_cells, samples, blocks, inside_count = {}, [], 0, 0
    highway_evidence, municipal_evidence = None, None
    policy = read_json(output / "matrix_applied.json")["regional_screening"]
    with ExitStack() as stack:
        domain = stack.enter_context(rasterio.open(PREPARED / "ontario_mask.tif"))
        old = {key: stack.enter_context(rasterio.open(owned(item["path"]))) for key, item in run["vector_masks"]["layers"].items() if item.get("status") == "ok"}
        new = {key: stack.enter_context(rasterio.open(owned(item["path"]))) for key, item in run["regional_vectors"]["layers"].items() if item.get("status") == "ok"}
        fractions = stack.enter_context(rasterio.open(owned(run["landcover"]["files"]["merged_fractions"]["path"])))
        flags = stack.enter_context(rasterio.open(owned(run["landcover"]["files"]["merged_flags"]["path"])))
        data = {t: {k: stack.enter_context(rasterio.open(output / f"{t}_{k}.tif")) for k in ("status", "reasons", "profiles")} for t in counts}
        for name, ds in [("fractions", fractions), ("flags", flags), *old.items(), *new.items(), *[(t + k, ds) for t, values in data.items() for k, ds in values.items()]]:
            check(ds.shape == domain.shape and ds.transform == domain.transform and ds.crs == domain.crs, "Misaligned raster: " + name)
        statuses, bits, state_masks = {}, {}, {}
        for t in counts:
            cat = run["reason_catalog"][t]
            check(len({v["bit"] for v in cat.values()}) == len(cat), "Duplicate reason bit: " + t)
            statuses[t] = np.array([p["status"] for p in run["profiles"][t]], "uint8")
            bits[t] = np.array([int(p.get("reason_bits", 0)) for p in run["profiles"][t]], "uint64")
            state_masks[t] = {state: np.uint64(sum(1 << v["bit"] for v in cat.values() if v["state"] == state)) for state in ("no", "unknown", "conditional", "context")}
            known_bits = np.uint64(sum(1 << v["bit"] for v in cat.values()))
            check(not np.any(bits[t] & ~known_bits), "Undeclared reason bits in profile dictionary")
            for entry in cat.values():
                check(int(entry["mask"]) == 1 << entry["bit"], "Catalog mask/bit mismatch")
            for index, p in enumerate(run["profiles"][t]):
                check(p["reasons"] == decode(bits[t][index], cat), f"Reason dictionary mismatch: {t}/{index}")
                check(all(k in cat for k in p["reasons"]), "Unknown reason")
                if index == 0:
                    check(p["status"] == 0 and int(bits[t][index]) == 0, "Profile zero is not outside")
                else:
                    code = 1 if bits[t][index] & state_masks[t]["no"] else (2 if bits[t][index] & (state_masks[t]["unknown"] | state_masks[t]["conditional"]) else 3)
                    check(p["status"] == code, f"Dictionary status/state precedence differs: {t}/{index}")
            meta = run["classification_metadata"][t]
            check(meta["assessment_level"] == "regional_preliminary" and meta["green_is_legal_clearance"] is False and bool(meta["due_diligence"]), "Missing preliminary-screen scope/due diligence")
            check(cat["adopted_unwilling_municipality"]["basis"] == "study", "Municipal listing misrepresented as law")
            for key in ("crown", "crop_woodland", "agricultural_cover_context"):
                check(cat[key]["state"] == "context", "Generic context made a blanket blocker: " + key)
            if t == "wind":
                for key in ("receptor_review", "airports"):
                    check(cat[key]["state"] == "conditional" and cat[key]["basis"] == "study", "Review proxy misrepresented as legal no-go")
            if "crown_restrictive_review" in new:
                check(cat["crown_policy_review"]["state"] == "conditional", "Unresolved Crown policy made a blanket legal no-go")
        to_wgs = Transformer.from_crs(domain.crs, 4326, always_xy=True)
        applied = read_json(output / "matrix_applied.json")
        adopted = applied["municipalities_policy"]["adopted_list_exclusion"]
        listing = read_json(owned(adopted["source_path"]))
        listed_ids = {str(item["official_boundary_match"]["id"]) for item in listing["entries"]
                      if item.get("official_boundary_match") and item["official_boundary_match"]["tier"] != "Upper Tier Municipality"}
        municipalities = pyogrio.read_dataframe(owned(run["vector_masks"]["layers"]["municipal"]["source_path"]))
        municipalities = municipalities[municipalities["MUNID"].astype(str).isin(listed_ids)].to_crs(domain.crs)
        for _, feature in municipalities.sort_values("MUNID").iterrows():
            interior = feature.geometry.buffer(-500)
            if interior.is_empty:
                continue
            point = interior.representative_point()
            row, col = domain.index(point.x, point.y)
            window = Window(col, row, 1, 1)
            if domain.read(1, window=window)[0, 0]:
                check(old["municipal"].read(1, window=window)[0, 0] > 0, "Native listed municipality interior missing from adopted mask")
                sample_cells["Direct-listed municipal interior"] = (row, col)
                municipal_evidence = {"MUNID": str(feature["MUNID"]), "point_wgs84": list(to_wgs.transform(point.x, point.y)),
                                      "selection": "Point inside a native directly matched municipality after500m inward buffer; no reliance on unused municipal interior raster band"}
                break
        check(municipal_evidence is not None, "No native directly listed municipal interior sample established")
        road_source = read_json(ROOT / "data/screening/manifests/additional_sources.json")["layers"]["roads"]
        road_path = owned(road_source["data_path"])
        road_types = pyogrio.read_dataframe(road_path, layer=road_source["layer"], columns=["ROAD_ELEMENT_TYPE"], read_geometry=False)
        physical_road_count = int((road_types["ROAD_ELEMENT_TYPE"] == "ROAD ELEMENT").sum())
        check(physical_road_count == 582227, "Unexpected physical-road count for the retained November25 snapshot")
        road_receipt = run["regional_vectors"]["layers"]["roads"]
        check(road_receipt.get("touched_cells", 0) > 0, "Empty road output admitted as coverage")
        check(road_receipt["source_inputs"][0]["selected_features"] == physical_road_count, "Road source selection differs from native attribute count")
        routes = pyogrio.read_dataframe(road_path, layer="ORN_ROUTE_NUMBER",
                                       columns=["ORN_ROAD_NET_ELEMENT_ID", "ROUTE_NUMBER"], read_geometry=False)
        route_ids = set(routes.loc[routes["ROUTE_NUMBER"].astype(str).isin(["401", "401.0"]), "ORN_ROAD_NET_ELEMENT_ID"])
        check(bool(route_ids), "Native route table contains no Highway401 segments")
        road_crs = pyogrio.read_info(road_path, layer=road_source["layer"])["crs"]
        highway_box = transform_bounds(4326, road_crs, -80.6, 43.25, -80.2, 43.6, densify_pts=21)
        road_features = pyogrio.read_dataframe(road_path, layer=road_source["layer"], bbox=highway_box,
                                               columns=["OGF_ID", "ROAD_ELEMENT_TYPE"])
        selected_roads = road_features[(road_features["OGF_ID"].isin(route_ids)) & (road_features["ROAD_ELEMENT_TYPE"] == "ROAD ELEMENT")].to_crs(domain.crs)
        for _, feature in selected_roads.iterrows():
            point = feature.geometry.interpolate(.5, normalized=True)
            row, col = domain.index(point.x, point.y)
            window = Window(col, row, 1, 1)
            if domain.read(1, window=window)[0, 0] and not old["built_up"].read(1, window=window)[0, 0]:
                check(new["roads"].read(1, window=window)[0, 0] > 0, "Known native Highway401 location missing from road mask")
                sample_cells["Highway 401 native route sample"] = (row, col)
                highway_evidence = {"route_number": 401, "OGF_ID": int(feature["OGF_ID"]),
                                    "native_line_midpoint_wgs84": list(to_wgs.transform(point.x, point.y)),
                                    "source_path": relative(road_path), "route_table": "ORN_ROUTE_NUMBER"}
                break
        check(highway_evidence is not None, "No independent rural Highway401 sample established")

        def select_sample(label, selected, window, north_only=False):
            if label in sample_cells:
                return
            positions = np.argwhere(selected)
            for rr, cc in positions[:100]:
                row, col = int(window.row_off + rr), int(window.col_off + cc)
                lon, lat = to_wgs.transform(*domain.xy(row, col))
                if not north_only or lat > 51.15:
                    sample_cells[label] = (row, col)
                    break

        for _, window in domain.block_windows(1):
            blocks += 1
            inside = domain.read(1, window=window) > 0
            inside_count += int(inside.sum())
            edge = domain.read(3, window=window) > 0
            f, fl = fractions.read(window=window), flags.read(window=window)
            ov = {k: ds.read(window=window) for k, ds in old.items()}
            nv = {k: ds.read(window=window) for k, ds in new.items()}
            municipal = (ov["municipal"][0] > 0) & inside
            urban = ((ov["built_up"][0] > 0) | (np.nan_to_num(f[9]) >= policy["urban_dominance_fraction"])) & inside
            roads = (nv["roads"][0] > 0) & inside
            water = ((fl[0] == 1) | (nv["water"][0] > 0)) & inside
            missing_cover = ((fl[8] != 0) | (np.nan_to_num(f[1]) < 1 - 1e-6) | edge) & inside
            full_building = ((ov["buildings"][1] > 0) | (nv["odb_buildings"][1] > 0) | (np.nan_to_num(f[10]) >= 1 - 1e-6)) & inside
            for t in counts:
                status, reason, profile = [data[t][k].read(1, window=window) for k in ("status", "reasons", "profiles")]
                cat = run["reason_catalog"][t]
                check(np.all(status[~inside] == 0) and np.all(reason[~inside] == 0) and np.all(profile[~inside] == 0), f"Outside-domain data: {t}/{window}")
                check(np.all((status[inside] >= 1) & (status[inside] <= 3)), "Invalid status")
                check(int(profile.max()) < len(statuses[t]), "Profile ID exceeds dictionary")
                check(np.array_equal(status, statuses[t][profile]) and np.array_equal(reason, bits[t][profile]), "Profile/status/reasons mismatch")
                has_no = (reason & state_masks[t]["no"]) != 0
                has_review = (reason & (state_masks[t]["unknown"] | state_masks[t]["conditional"])) != 0
                expected_status = np.where(~inside, 0, np.where(has_no, 1, np.where(has_review, 2, 3)))
                check(np.array_equal(status, expected_status), "Independent reason-state precedence failed")
                expected_reasons = {"built_up": urban, "water": water, "mapped_road_cell": roads,
                    "occupied_buildings": full_building, "missing_regional_land_cover": missing_cover,
                    "crop_woodland": (fl[3] == 1) & inside, "agricultural_cover_context": (fl[5] == 1) & inside,
                    "adopted_unwilling_municipality": municipal if t == "wind" else np.zeros(inside.shape, bool),
                    "receptor_review": (nv["building_review550"][0] > 0) & inside if t == "wind" else np.zeros(inside.shape, bool),
                    "airports": ((nv["airports_wind_review6000"][0] if t == "wind" else ov["airports"][0]) > 0) & inside}
                for source, key in (("wetlands", "wetlands"), ("protected", "protected"), ("agriculture_historic", "agricultural_land_base")):
                    expected_reasons[key] = (nv[source][0] > 0) & inside
                if "crown_context" in nv:
                    expected_reasons["crown"] = (nv["crown_context"][0] > 0) & inside
                if "crown_restrictive_review" in nv:
                    expected_reasons["crown_policy_review"] = (nv["crown_restrictive_review"][0] > 0) & inside
                for key, expected in expected_reasons.items():
                    actual = (reason & np.uint64(1 << cat[key]["bit"])) != 0
                    check(np.array_equal(actual, expected), f"Native source/reason mismatch: {t}/{key}/{window}")
                check(np.all(status[urban | roads | water | full_building] == 1), "Physical exclusion lost")
                if t == "wind":
                    check(np.all(status[municipal] == 1), "Direct-listed municipality not fully excluded")
                check(np.all(status[missing_cover & ~has_no] == 2), "Missing cover became potential")
                check(not np.any((status == 3) & (has_no | has_review)), "Potential has unresolved regional blocker")
                counts[t] += np.bincount(status.ravel(), minlength=4)
                histograms[t] += np.bincount(profile.ravel(), minlength=len(histograms[t]))
                if t == "wind":
                    select_sample("Northern wind potential example", inside & (status == 3), window, north_only=True)
                else:
                    select_sample("Solar potential example", inside & (status == 3), window)
            select_sample("Rural actual-road crossing", roads & ~urban & ~water, window)
            if blocks % 100 == 0:
                print(f"Independently checked {blocks} regional blocks", flush=True)
        to_grid = Transformer.from_crs(4326, domain.crs, always_xy=True)
        for label, lon, lat in (("Toronto city", -79.4, 43.7), ("Ottawa city", -75.7, 45.35)):
            sample_cells[label] = domain.index(*to_grid.transform(lon, lat))
        for label, (row, col) in sample_cells.items():
            window = Window(col, row, 1, 1)
            sample = {"label": label, "row": row, "col": col,
                      "cell_centre_wgs84": list(to_wgs.transform(*domain.xy(row, col))), "technologies": {}}
            for t in counts:
                status = int(data[t]["status"].read(1, window=window)[0, 0])
                reason = int(data[t]["reasons"].read(1, window=window)[0, 0])
                sample["technologies"][t] = {"status": status, "reason_bits": str(reason), "reason_ids": decode(reason, run["reason_catalog"][t])}
                if label in {"Toronto city", "Ottawa city", "Highway 401 native route sample"}:
                    check(status == 1, label + " unexpectedly not excluded for " + t)
                if label == "Direct-listed municipal interior" and t == "wind":
                    check(status == 1, "Native listed municipality interior not excluded for wind")
            samples.append(sample)
    results = {}
    for t in counts:
        actual = {str(i): int(counts[t][i]) for i in (1, 2, 3)}
        check(actual == run["cell_counts"][t] and sum(actual.values()) == inside_count, "Saved counts differ from full raster")
        reason_counts = {str(i): {} for i in (1, 2, 3)}
        for key, entry in run["reason_catalog"][t].items():
            selected = (bits[t] & np.uint64(1 << entry["bit"])) != 0
            for state in (1, 2, 3):
                reason_counts[str(state)][key] = int(histograms[t][selected & (statuses[t] == state)].sum())
        results[t] = {"status_counts": actual, "reason_counts_by_status": reason_counts,
                      "profile_count": len(histograms[t]), "observed_profile_count": int(np.count_nonzero(histograms[t]))}
    check("Rural actual-road crossing" in sample_cells, "No rural road-mask sample found")
    return {"checked_blocks": blocks, "ontario_cells": inside_count, "technologies": results, "samples": samples,
            "physical_road_source_features": physical_road_count, "highway_source_evidence": highway_evidence,
            "municipal_source_evidence": municipal_evidence,
            "sample_selection": "Cities are fixed locations; other examples are deterministic cells selected from actual source/status masks, not confirmed viable projects."}


def audit_display(output, run):
    receipt = read_json(output / "display_export.json")
    check(receipt["run_sha256"] == sha256(output / "run.json"), "Display/analysis run mismatch")
    for name, expected in receipt["files"].items():
        check(sha256(output / name) == expected, "Display file changed: " + name)
    bundle = read_json(output / "map_bundle.json")
    check(bundle["profiles"] == run["profiles"] and contains_original(run["reason_catalog"], bundle["reasonCatalog"]), "Display dictionary dropped/changed analytical evidence")
    check(bundle["cellCounts"] == run["cell_counts"], "Display status counts differ")
    check(bundle["maxNativeZoom"] == 9 and bundle["tileSize"] == 256, "Unexpected native display grid")
    zoom, size = 9, 256
    span = WORLD_HALF * 2 / 2**zoom
    report = {}
    for t in ("wind", "solar"):
        keys = sorted(k for k in bundle["tiles"][t] if k.startswith("9/"))
        check(bool(keys), "No native display tiles")
        observed, pixels = set(), 0
        # Every dictionary ID must survive the advertised RGB encoding, whether
        # or not nearest-neighbour display resampling retains that rare profile.
        ids = np.arange(len(bundle["profiles"][t]), dtype="uint32")
        check(int(ids.max()) < 2**24, "Profile dictionary exceeds RGB encoding")
        encoded = np.stack(((ids >> 16) & 255, (ids >> 8) & 255, ids & 255), axis=-1).astype("uint8").astype("uint32")
        check(np.array_equal(ids, (encoded[:, 0] << 16) | (encoded[:, 1] << 8) | encoded[:, 2]), "Profile RGB round trip failed")
        with rasterio.open(output / f"{t}_profiles.tif") as source:
            left, bottom, right, top = transform_bounds(source.crs, 3857, *source.bounds, densify_pts=41)
            x0, x1 = max(0, math.floor((left + WORLD_HALF) / span)), min(2**zoom-1, math.floor((right + WORLD_HALF) / span))
            y0, y1 = max(0, math.floor((WORLD_HALF-top) / span)), min(2**zoom-1, math.floor((WORLD_HALF-bottom) / span))
            transform = from_origin(-WORLD_HALF+x0*span, WORLD_HALF-y0*span, span/size, span/size)
            with WarpedVRT(source, crs=3857, transform=transform, width=(x1-x0+1)*size, height=(y1-y0+1)*size,
                           resampling=Resampling.nearest, nodata=0, warp_mem_limit=64) as vrt:
                for index, key in enumerate(keys):
                    _, x, y = map(int, key.split("/"))
                    rgba = np.asarray(Image.open(io.BytesIO(base64.b64decode(bundle["tiles"][t][key]))))
                    check(rgba.shape == (size, size, 4), "Unexpected native PNG shape")
                    rgb = rgba.astype("uint32")
                    decoded = (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]
                    expected = vrt.read(1, window=Window((x-x0)*size, (y-y0)*size, size, size))
                    check(np.array_equal(decoded, expected), "Native PNG/source profile mismatch: " + t + "/" + key)
                    check(np.array_equal(rgba[..., 3], np.where(expected > 0, 255, 0)), "Native PNG alpha mismatch")
                    check(int(decoded.max()) < len(ids), "PNG profile ID out of range")
                    observed.update(int(v) for v in np.unique(decoded))
                    pixels += size*size
                    if (index+1) % 250 == 0:
                        print(f"Verified {t}: {index+1}/{len(keys)} native display tiles", flush=True)
        report[t] = {"native_tiles_checked": len(keys), "native_pixels_checked": pixels,
                     "all_dictionary_ids_rgb_roundtrip": len(ids), "observed_native_profile_count": len(observed),
                     "dictionary_ids_not_observed_at_native_display_resolution": sorted(set(map(int, ids)) - observed)}
    return {"status": "passed", "native_zoom": zoom, "technologies": report,
            "scope": "Every stored native zoom-9 PNG pixel compared against independently read nearest-neighbour source profile TIFF; every dictionary ID tested for RGB round trip.",
            "bundle_sha256": sha256(output / "map_bundle.json"), "display_export_sha256": sha256(output / "display_export.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=DEFAULT_RUN)
    args = parser.parse_args()
    output = owned(args.run)
    check(output.is_relative_to((ROOT / "outputs/screening").resolve()), "Run outside screening outputs")
    started = time.monotonic()
    run = read_json(output / "run.json")
    check(run.get("assessment_level") == "regional_preliminary" and run.get("public_sources_only") is True
          and run.get("scoring_enabled") is False and run.get("ranking_enabled") is False, "Not a public unranked regional run")
    files = audit_inputs(output, run)
    rasters = audit_rasters(output, run)
    display = audit_display(output, run)
    for index, item in enumerate(files.values()):
        check(sha256(owned(item["path"])) == item["sha256"], "File changed during verification: " + item["path"])
        if (index+1) % 200 == 0:
            print(f"Rechecked {index+1} source/preparation fingerprints", flush=True)
    result = {"schema_version": 1, "status": "passed", "verified_utc": utc_now(), "run_id": run["run_id"],
              "runtime_seconds": round(time.monotonic()-started, 2),
              "scope": "Independent integrity, full-raster regional evidence and all native-display pixels. Not a legal, field, noise or site-feasibility certification.",
              "code_hash_interpretation": "Current code fingerprint captured at audit time; not a signed historical execution record.",
              "input_hash_manifest": list(files.values()), "unchanged_after_verification": True,
              "raster_checks": rasters, "display_checks": display,
              "checks_passed": ["Native/source/prepared/output hashes and receipts verified",
                  "All status/reason/profile relationships and precedence checked independently",
                  "All direct-listed municipal cells excluded for wind; no solar transfer",
                  "All built-up, road, water and full-building conflict cells excluded",
                  "Missing cover retained locally; green contains no blocking reason",
                  "Context retained on potential and project due diligence not represented as clearance",
                  "All native zoom-9 PNG pixels agree with source profile TIFFs"]}
    write_json(output / "independent_verification.json", result)
    print("Independent regional verification passed:", relative(output / "independent_verification.json"), flush=True)


if __name__ == "__main__":
    main()
