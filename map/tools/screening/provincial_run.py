"""Apply the unranked siting matrix to retained public evidence across Ontario.

Offline, repeatable, block-based analysis. It deliberately cannot turn missing
legal/design evidence into a pass. Original acquisitions and scored pilot outputs
are read-only. A 250 m result is a regional screen, not a parcel approval.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import rasterize
from shapely import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, DATA, owned, read_json, relative, sha256, utc_now, write_json
from provincial_rules import classify_siting, decode_reasons
from provincial_grid import conservative_boundary_mask

PREPARED = DATA / "prepared/ontario_siting"
DEFAULT_RUN = ROOT / "outputs/screening/2026-11-25-ontario-siting-01"

# source ID -> reason input; point/line records only flag a containing cell.
REVIEW_LAYERS = {
    "specialty_crops": "specialty_crops", "agricultural_land_base": "agricultural_land_base",
    "protected": "protected", "wetlands": "wetlands", "streams": "streams",
    "ansi": "ansi", "natural_heritage": "natural_heritage", "airports": "airports",
    "crown": "crown", "reserve": "reserve", "clean_generation": "clean_generation",
    "wind_turbines": "wind_turbines", "hydro_lines": "property_row_review",
    "roads": "property_row_review",
    "hydro_sites": "property_row_review",
}
PHYSICAL_LAYERS = {"built_up": "built_up", "buildings": "occupied_buildings",
                   "water": "water"}
COLORS = {0: [0, 0, 0, 0], 1: [202, 63, 65, 210], 2: [230, 172, 53, 172],
          3: [35, 145, 95, 205]}
LABELS = {1: "Excluded", 2: "Uncertain", 3: "Potentially buildable"}


def polygon_parts(geometry):
    if geometry.geom_type == "Polygon":
        yield geometry
    elif geometry.geom_type in {"MultiPolygon", "GeometryCollection"}:
        for part in geometry.geoms:
            yield from polygon_parts(part)


def occupancy_masks(geometries, shape, transform):
    """Touched and conservative whole-cell occupancy, without arbitrary buffers.

    A polygon's boundary touching a cell prevents whole-cell exclusion. This is
    deliberately conservative around seams/holes; a point never occupies a cell.
    """
    geometries = [g for g in geometries if g is not None and not g.is_empty]
    if not geometries:
        return np.zeros(shape, "uint8"), np.zeros(shape, "uint8")
    touched = rasterize(((g, 1) for g in geometries), out_shape=shape,
                        transform=transform, all_touched=True, dtype="uint8")
    polygons = [part for g in geometries for part in polygon_parts(g)]
    if not polygons:
        return touched, np.zeros(shape, "uint8")
    centre = rasterize(((g, 1) for g in polygons), out_shape=shape,
                       transform=transform, all_touched=False, dtype="uint8")
    boundary = conservative_boundary_mask([g.boundary for g in polygons], shape, transform)
    centre[boundary > 0] = 0
    return touched, centre


def sources():
    original = read_json(DATA / "manifests/vectors.json")["layers"]
    provincial = read_json(DATA / "manifests/provincial_sources.json")["layers"]
    # Full-source expansions replace regional extracts only in this new analysis.
    return {**original, **{k: v for k, v in provincial.items()
                          if v.get("status") == "ok" and v.get("geojson")}}


def prepare_masks():
    grid = read_json(PREPARED / "grid.json")
    grid_hash = sha256(PREPARED / "grid.json")
    output = PREPARED / "vectors"
    output.mkdir(parents=True, exist_ok=True)
    with rasterio.open(PREPARED / "ontario_mask.tif") as domain:
        profile = domain.profile.copy()
        profile.update(count=2, dtype="uint8", nodata=None, compress="deflate", predictor=1)
        shape, transform, crs = domain.shape, domain.transform, domain.crs
    records = {}
    source_records = sources()
    identifiers = list(dict.fromkeys([*PHYSICAL_LAYERS, *REVIEW_LAYERS, "municipal"]))
    for name in identifiers:
        record = source_records.get(name, {})
        if record.get("status") != "ok" or not record.get("geojson"):
            records[name] = {"status": "missing", "reason": "No admitted retained source"}
            continue
        source = owned(record["geojson"])
        actual_hash = sha256(source)
        if actual_hash != record["sha256"]:
            raise ValueError(f"Source changed: {name}")
        destination = output / (name + ".tif")
        receipt = output / (name + ".json")
        expected = {"source_sha256": actual_hash, "grid_sha256": grid_hash,
                    "algorithm": "touched_and_strict_interior_v2"}
        if name == "municipal":
            listing_path = ROOT / "data/public_sources/wco-september-2025.json"
            expected["listing_sha256"] = sha256(listing_path)
        if receipt.exists() and destination.exists():
            old = read_json(receipt)
            if all(old.get(k) == v for k, v in expected.items()) and old["sha256"] == sha256(destination):
                records[name] = old
                print("Reusing mask", name, flush=True)
                continue
        print("Preparing mask", name, flush=True)
        frame = gpd.read_file(source, engine="pyogrio")
        original_count = len(frame)
        if name == "municipal":
            listing = read_json(listing_path)
            ids = {str(e["official_boundary_match"]["id"]) for e in listing["entries"]
                   if e.get("official_boundary_match") and
                   e["official_boundary_match"]["tier"] != "Upper Tier Municipality"}
            frame = frame[frame["MUNID"].astype(str).isin(ids)].copy()
        invalid = ~frame.geometry.is_valid
        repair_count = int(invalid.sum())
        if repair_count:
            frame.loc[invalid, "geometry"] = frame.geometry[invalid].map(make_valid)
        frame = frame.to_crs(crs)
        empty = int((frame.geometry.isna() | frame.geometry.is_empty).sum())
        geometries = list(frame.geometry)
        if name in PHYSICAL_LAYERS:
            touched, interior = occupancy_masks(geometries, shape, transform)
        else:
            selected = [g for g in geometries if g is not None and not g.is_empty]
            touched = rasterize(((g, 1) for g in selected), out_shape=shape,
                                transform=transform, all_touched=True, dtype="uint8") if selected else np.zeros(shape, "uint8")
            interior = np.zeros(shape, "uint8")
        with rasterio.open(destination, "w", **profile) as dataset:
            dataset.write(touched, 1)
            dataset.write(interior, 2)
            dataset.set_band_description(1, "source_intersects_cell")
            dataset.set_band_description(2, "polygon_covers_cell_without_boundary_touch")
            dataset.update_tags(source=record["source_url"], interpretation="No distance buffers; whole-cell physical occupancy only")
        result = {**expected, "status": "ok", "path": relative(destination),
                  "sha256": sha256(destination), "source_path": relative(source),
                  "source_url": record["source_url"], "license": record["license"],
                  "retrieved_utc": record.get("retrieved_utc"),
                  "scope": record.get("scope"), "source_features": original_count,
                  "selected_features": len(frame), "repaired_in_prepared_copy": repair_count,
                  "empty_geometries": empty, "limitations": record.get("limitations", []),
                  "touched_cells": int(np.count_nonzero(touched)),
                  "interior_cells": int(np.count_nonzero(interior))}
        write_json(receipt, result)
        records[name] = result
        del frame, geometries, touched, interior
    manifest = {"grid_sha256": grid_hash, "prepared_utc": utc_now(), "layers": records,
                "interpretation": "Touched is a flag; interior is eligible for physical exclusion only. No absence claims from source footprints."}
    write_json(PREPARED / "vector_masks.json", manifest)
    return manifest


def run(output=DEFAULT_RUN):
    output = Path(output).resolve()
    if not output.is_relative_to((ROOT / "outputs/screening").resolve()):
        raise ValueError("Siting runs must stay in this project's outputs/screening")
    output.mkdir(parents=True, exist_ok=True)
    if (output / "run.json").exists():
        raise FileExistsError("Completed run preserved. Choose a new --output folder.")
    masks_manifest = prepare_masks()
    matrix_path = DATA / "config/siting_matrix.json"
    spec = read_json(matrix_path)
    grid = read_json(PREPARED / "grid.json")
    # Snapshot the exact accepted specification rather than changing history.
    write_json(output / "matrix_applied.json", spec)
    checks = {
        "current_agricultural_designations": False, "planning_rules": False,
        "municipal_positions": False, "protected_wetland_classification": False,
        "ecology_hazards": False, "receptors": False, "property_row": False,
        "aviation": False, "occupied_infrastructure": False, "land_jurisdiction": False,
    }
    totals = {t: {str(s): 0 for s in LABELS} for t in ("wind", "solar")}
    catalogs = {}
    profiles = {t: [{"status": 0, "reasons": []}] for t in totals}
    lookups = {t: {} for t in totals}
    metadata = {}
    provenance = {}
    for name, record in masks_manifest["layers"].items():
        if record.get("status") != "ok":
            continue
        reason = (PHYSICAL_LAYERS.get(name) or REVIEW_LAYERS.get(name)
                  or ("wco_direct_listing" if name == "municipal" else name))
        evidence = provenance.setdefault(reason, {"public": True, "source_urls": [], "inputs": []})
        evidence["source_urls"].append(record["source_url"])
        evidence["inputs"].append({k: record.get(k) for k in ("source_path", "source_sha256", "scope", "retrieved_utc", "limitations")})
    crop_record = read_json(DATA / "manifests/rasters.json")["layers"]["crop_cover"]
    crop_source = crop_record.get("source_url") or "https://open.canada.ca/data/en/dataset/ba2645d5-4458-414d-b196-6303ac06c1c9"
    for reason in ("water", "built_up", "crop_wetland", "physical_partial"):
        evidence = provenance.setdefault(reason, {"public": True, "source_urls": [], "inputs": []})
        evidence["source_urls"].append(crop_source)
    provenance.setdefault("wco_direct_listing", {}).setdefault("source_urls", []).append(
        "https://www.windconcernsontario.ca/wp-content/uploads/2025/09/Unwilling-Hosts-September-2025.pdf")
    provenance["wco_direct_listing"].update(publication_month="2025-09",
        note="Secondary wind-host compilation. Geometry retrieval dates are not current council decision dates.")
    with ExitStack() as stack:
        domain = stack.enter_context(rasterio.open(PREPARED / "ontario_mask.tif"))
        crop = stack.enter_context(rasterio.open(PREPARED / "crop_fractions.tif"))
        flags = stack.enter_context(rasterio.open(PREPARED / "crop_flags.tif"))
        vectors = {k: stack.enter_context(rasterio.open(owned(v["path"])))
                   for k, v in masks_manifest["layers"].items() if v.get("status") == "ok"}
        for name, dataset in [("crop", crop), ("crop_flags", flags), *vectors.items()]:
            if dataset.shape != domain.shape or dataset.transform != domain.transform or dataset.crs != domain.crs:
                raise ValueError(f"Prepared raster is not aligned with Ontario grid: {name}")
        profile = domain.profile.copy()
        profile.update(count=1, compress="deflate", predictor=1, nodata=0)
        outputs = {}
        for technology in totals:
            outputs[technology] = {
                "status": stack.enter_context(rasterio.open(output / (technology + "_status.tif"), "w", **{**profile, "dtype": "uint8"})),
                "reasons": stack.enter_context(rasterio.open(output / (technology + "_reasons.tif"), "w", **{**profile, "dtype": "uint64"})),
                "profiles": stack.enter_context(rasterio.open(output / (technology + "_profiles.tif"), "w", **{**profile, "dtype": "uint32"})),
            }
        for number, (_, window) in enumerate(domain.block_windows(1)):
            inside = domain.read(1, window=window).astype(bool)
            if not inside.any():
                for datasets in outputs.values():
                    for dataset in datasets.values():
                        dataset.write(np.zeros(inside.shape, dataset.dtypes[0]), 1, window=window)
                continue
            edge = domain.read(3, window=window).astype(bool)
            fraction = crop.read(window=window)
            crop_flags = flags.read(window=window)
            # Only almost wholly occupied cells receive an exclusion; mixed
            # cells preserve smaller available portions and remain unresolved.
            complete = (np.nan_to_num(fraction[1]) >= 1 - 1e-6) & (crop_flags[3] == 0)
            water_full = (np.nan_to_num(fraction[3]) >= 1 - 1e-6) & complete
            built_full = (np.nan_to_num(fraction[4]) >= 1 - 1e-6) & complete
            combined_full = (np.nan_to_num(fraction[3] + fraction[4]) >= 1 - 1e-6) & complete
            partial = ((crop_flags[0] == 1) | (crop_flags[1] == 1)) & ~combined_full
            masks = {"water": water_full | (combined_full & (fraction[3] > 0)),
                     "built_up": built_full | (combined_full & (fraction[4] > 0)),
                     "physical_partial": partial, "boundary_edge": edge,
                     "crop_wetland": crop_flags[2] == 1}
            for name, dataset in vectors.items():
                value = dataset.read(window=window)
                touched, interior = value[0].astype(bool), value[1].astype(bool)
                if name in PHYSICAL_LAYERS:
                    key = PHYSICAL_LAYERS[name]
                    masks[key] = masks.get(key, False) | interior
                    masks["physical_partial"] |= touched & ~interior
                elif name == "municipal":
                    masks["wco_direct_listing"] = touched
                elif name in REVIEW_LAYERS:
                    key = REVIEW_LAYERS[name]
                    masks[key] = masks.get(key, False) | touched
            # Coverage means a completed required check, never merely a download.
            # Valid land-cover classes do not certify the completeness/currentness
            # of occupied buildings and water features. That combined check is
            # unresolved even inside the downloaded crop/source footprint.
            coverage = {**checks, "physical_cover": False}
            for technology, datasets in outputs.items():
                result = classify_siting(spec, technology, inside, masks,
                                         coverage=coverage, provenance=provenance,
                                         agricultural_profile="general_ontario")
                status, reasons = result["status"], result["reasons"]
                catalog = result["reason_catalog"]
                catalogs[technology] = catalog
                metadata[technology] = result.get("metadata", {})
                for s in LABELS:
                    totals[technology][str(s)] += int(np.count_nonzero(status == s))
                pairs = np.rec.fromarrays([status.ravel(), reasons.ravel()], names="status,reasons")
                unique, inverse = np.unique(pairs, return_inverse=True)
                remap = np.zeros(len(unique), "uint32")
                for index, item in enumerate(unique):
                    code, bits = int(item["status"]), int(item["reasons"])
                    if not code:
                        continue
                    key = (code, bits)
                    if key not in lookups[technology]:
                        lookups[technology][key] = len(profiles[technology])
                        profiles[technology].append({"status": code, "reason_bits": str(bits),
                                                     "reasons": decode_reasons(bits)})
                    remap[index] = lookups[technology][key]
                datasets["status"].write(status, 1, window=window)
                datasets["reasons"].write(reasons, 1, window=window)
                datasets["profiles"].write(remap[inverse].reshape(status.shape), 1, window=window)
            if number % 100 == 0:
                print("Classifying provincial block", number, flush=True)
        for technology, datasets in outputs.items():
            for kind, dataset in datasets.items():
                dataset.update_tags(matrix=spec["version"], technology=technology,
                                    agricultural_profile="general_ontario", scoring_enabled="false",
                                    interpretation="250 m regional evidence screen; not parcel approval", kind=kind)
    document = {"schema_version": 1, "run_id": output.name, "created_utc": utc_now(),
                "matrix_version": spec["version"], "matrix_sha256": sha256(output / "matrix_applied.json"),
                "agricultural_profile": "general_ontario", "scoring_enabled": False,
                "ranking_enabled": False, "public_sources_only": True,
                "coverage_status": "Province-wide domain; required evidence incomplete",
                "grid": grid, "status_labels": LABELS, "colors": COLORS, "cell_counts": totals,
                "area_note": "Cell counts × 0.0625 km² include touched boundary cells; approximate grid footprint, not surveyed land area.",
                "profiles": profiles, "reason_catalog": catalogs, "classification_metadata": metadata,
                "required_checks_resolved": checks, "vector_masks": masks_manifest,
                "interpretation": [
                    "Excluded is a mapped physical conflict or an admitted no-go rule; it is not automatically a legal prohibition.",
                    "A mixed 250 m cell remains uncertain. Individual occupied footprints may still be unavailable within it.",
                    "Green requires all required mapped checks resolved; absent source records are not clearance.",
                    "Wind and solar are evaluated separately. Their colours may match while their review reasons differ.",
                    "The general Ontario profile does not apply LT2 procurement exclusions or infer legal designations from crops.",
                    "No resource quality, road/grid proximity, cost, score or ranking is used.",
                ],
                "files": {name: sha256(output / name) for name in
                          [t + "_" + kind + ".tif" for t in totals for kind in ("status", "reasons", "profiles")]}}
    write_json(output / "run.json", document)
    print(json.dumps(totals), flush=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    prepare_masks() if args.prepare_only else run(args.output)
