"""Prepare native-vector evidence masks without changing source inputs or old masks.

All outputs use the existing Ontario 250 m grid. Spatial queries include a halo
for review buffers; full source geometry is projected only in bounded batches.
Zero means no intersecting *mapped* feature, never verified real-world absence.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys
import time
import warnings
from zipfile import ZipFile

import geopandas as gpd
import numpy as np
import pyogrio
import rasterio
from rasterio.features import rasterize
from rasterio.windows import Window, bounds as window_bounds
from rasterio.warp import transform_bounds
from shapely import make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, DATA, owned, read_json, relative, sha256, utc_now, write_json
from provincial_run import occupancy_masks

PREPARED = DATA / "prepared/ontario_siting"
OUTPUT = PREPARED / "regional_v3_vectors"
MANIFEST = PREPARED / "regional_vectors.json"
ALGORITHM = "native_spatial_blocks_v3_250m_2026-11-25"
BUFFER_QUAD_SEGS = 16
CHUNK_FEATURES = 4096
QUERY_PAGE_FEATURES = 50000
ROAD_WHERE = "ROAD_ELEMENT_TYPE = 'ROAD ELEMENT'"
MASK_NAMES = ["water", "wetlands", "protected", "roads", "building_review550",
              "airports_wind_review6000", "agriculture_historic", "odb_buildings",
              "crown_context", "crown_restrictive_review"]


def physical_roads(values):
    """Only explicit physical road elements; unknown/ferry/virtual are not roads."""
    return np.asarray([value == "ROAD ELEMENT" for value in values], dtype=bool)


def expanded_source_bbox(bounds, target_crs, source_crs, buffer_m=0):
    # Circumscribed 64-edge buffer approximation encloses the stated radius.
    radius = buffer_m / math.cos(math.pi / (4 * BUFFER_QUAD_SEGS))
    west, south, east, north = bounds
    result = transform_bounds(target_crs, source_crs, west - radius - .01,
                              south - radius - .01, east + radius + .01,
                              north + radius + .01, densify_pts=101)
    # Numerical envelope padding only; it is not applied to source geometry.
    epsilon = 1e-7 if rasterio.crs.CRS.from_user_input(source_crs).is_geographic else .01
    return (result[0] - epsilon, result[1] - epsilon, result[2] + epsilon, result[3] + epsilon)


def geometry_mask(geometries, shape, transform, buffer_m=0, interior=False):
    geoms = [g for g in geometries if g is not None and not g.is_empty]
    if buffer_m:
        radius = buffer_m / math.cos(math.pi / (4 * BUFFER_QUAD_SEGS))
        geoms = [g.buffer(radius, quad_segs=BUFFER_QUAD_SEGS) for g in geoms]
    if interior:
        return occupancy_masks(geoms, shape, transform)
    touched = rasterize(((g, 1) for g in geoms), out_shape=shape, transform=transform,
                        all_touched=True, dtype="uint8") if geoms else np.zeros(shape, "uint8")
    return touched, None


def intersects_bounds(a, b):
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def source_query_pages(source, bbox, page_size=QUERY_PAGE_FEATURES):
    """Read every matched native record in bounded pages, including the tail."""
    offset = 0
    while True:
        # OpenFileGDB evaluates attribute filters after ignored-field selection:
        # do not discard a field referenced by WHERE or every row can disappear.
        columns = source.get("filter_columns", None if source.get("where") else [])
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=r"Measured \(M\) geometry types are not supported.*", category=UserWarning)
            frame = pyogrio.read_dataframe(source["path"], layer=source["layer"], bbox=bbox,
                where=source.get("where"), columns=columns, skip_features=offset, max_features=page_size)
        if len(frame):
            yield frame
        if len(frame) < page_size:
            return
        offset += len(frame)


def source_record(key, record):
    """Verify native file hashes once and expose a compact provenance record."""
    source = owned(record.get("data_path") or record["geojson"])
    evidence = {k: record.get(k) for k in ("source_url", "license", "retrieved_utc", "scope", "limitations")}
    evidence.update(id=key, path=relative(source), layer=record.get("layer"),
                    feature_count=record["feature_count"], public=True)
    if record.get("native_files_manifest"):
        manifest = owned(record["native_files_manifest"])
        if sha256(manifest) != record["native_files_manifest_sha256"]:
            raise ValueError(f"Native source manifest changed: {key}")
        for member in read_json(manifest)["files"]:
            if sha256(owned(member["path"])) != member["sha256"]:
                raise ValueError(f"Native source member changed: {member['path']}")
        evidence.update(native_files_manifest=relative(manifest),
                        native_files_manifest_sha256=record["native_files_manifest_sha256"],
                        archive=record["archive"], archive_sha256=record["archive_sha256"])
    else:
        if sha256(source) != record["sha256"]:
            raise ValueError(f"Source hash changed: {key}")
        evidence["sha256"] = record["sha256"]
    info = pyogrio.read_info(source, layer=evidence["layer"])
    if info["features"] != evidence["feature_count"]:
        raise ValueError(f"Native source count changed: {key}")
    return {"path": source, "layer": evidence["layer"], "crs": info["crs"],
            "bounds": info["total_bounds"], "evidence": evidence}


def indexed_geojson(key, record, columns=None):
    """Prepare a geometry-only index for small retained GeoJSONs; raw stays intact."""
    source = source_record(key, record)
    destination = OUTPUT / "indexes" / (key + ".gpkg")
    receipt_path = destination.with_suffix(".json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        receipt = read_json(receipt_path)
        if (receipt["source_sha256"] != record["sha256"] or sha256(destination) != receipt["sha256"]
                or receipt.get("retained_attribute_columns", []) != (columns or [])):
            raise ValueError(f"Prepared source index mismatch: {destination}")
    else:
        # Largest input here is 143 MB / 201k records, never a multi-GB source.
        frame = pyogrio.read_dataframe(source["path"], columns=columns or [])
        if len(frame) != record["feature_count"]:
            raise ValueError("Indexed source feature count mismatch")
        temporary = destination.with_suffix(".part.gpkg")
        if temporary.exists():
            raise FileExistsError(f"Interrupted index retained: {temporary}")
        pyogrio.write_dataframe(frame, temporary, layer=key, driver="GPKG", geometry_type="Unknown")
        temporary.replace(destination)
        write_json(receipt_path, {"source_path": relative(source["path"]), "source_sha256": record["sha256"],
                                 "sha256": sha256(destination), "feature_count": len(frame),
                                 "retained_attribute_columns": columns or [],
                                 "processing": "Geometry-only spatial index; no projection, simplify, repair or coordinate rounding"})
    source["path"], source["layer"] = destination, key
    source["evidence"]["prepared_index"] = relative(destination)
    source["evidence"]["prepared_index_sha256"] = sha256(destination)
    return source


def agriculture_source():
    record = read_json(DATA / "manifests/vectors.json")["layers"]["agricultural_land_base"]
    archive = owned(record["source_archive"])
    if sha256(archive) != record["source_archive_sha256"]:
        raise ValueError("Agricultural native archive changed")
    # GDAL accesses the complete retained native file geodatabase directly.
    with ZipFile(archive) as z:
        gdb_name = next(n.split("/")[0] for n in z.namelist() if ".gdb/" in n)
    path = f"/vsizip/{archive}/{gdb_name}"
    layer = record["source_layer"]
    info = pyogrio.read_info(path, layer=layer)
    return {"path": path, "layer": layer, "crs": info["crs"], "bounds": info["total_bounds"],
            "evidence": {"id": "agriculture_historic", "path": relative(archive),
                "sha256": record["source_archive_sha256"], "layer": layer, "feature_count": int(info["features"]),
                "source_url": record["source_url"], "license": record["license"], "public": True,
                "retrieved_utc": record["retrieved_utc"], "scope": "Complete 2018 Greater Golden Horseshoe native archive, not the former pilot subset",
                "limitations": ["Historical 2018 regional agricultural base, not current municipal designations or Ontario-wide absence evidence.", *record.get("limitations", [])]}}


def odb_sources():
    manifest_path = DATA / "manifests/additional_buildings.json"
    if not manifest_path.exists():
        raise ValueError("Complete Ontario ODB source manifest is required for building masks")
    manifest = read_json(manifest_path)
    if (manifest.get("status") != "complete" or len(manifest.get("parts", [])) != 3
            or any(p.get("status") != "complete" for p in manifest["parts"])):
        raise ValueError("All three Ontario ODB packages must be complete before building masks")
    result = []
    for part in manifest.get("parts", []):
        for item in part.get("gpkg_files", []):
            path = owned(item["path"])
            if sha256(path) != item["sha256"]:
                raise ValueError(f"ODB source hash mismatch: {path}")
            for layer in item["layers"]:
                info = pyogrio.read_info(path, layer=layer["name"])
                if not info.get("geometry_type"):
                    continue
                if info["features"] != layer["feature_count"]:
                    raise ValueError(f"ODB source count mismatch: {path}")
                result.append({"path": path, "layer": layer["name"], "crs": info["crs"], "bounds": info["total_bounds"],
                    "evidence": {"id": path.stem, "path": relative(path), "sha256": item["sha256"], "layer": layer["name"],
                        "feature_count": int(info["features"]), "source_url": manifest.get("source_url", "https://www.statcan.gc.ca/en/lode/databases/odb"),
                        "license": manifest.get("licence", manifest.get("license", "Statistics Canada Open Licence")), "public": True,
                        "retrieved_utc": manifest.get("completed_at"),
                        "scope": "Complete available Ontario part of Statistics Canada ODB v3",
                        "limitations": ["Inventory coverage is incomplete and concentrated in larger cities. Provider collection in 2024–2025 is not the observation date of every footprint.", "Footprints do not establish dwelling use, current occupancy, present condition or legal noise receptor status."]}})
    if len(result) != 3:
        raise ValueError(f"Expected three native Ontario ODB layers, found {len(result)}")
    return result


def definitions(requested):
    additional = read_json(DATA / "manifests/additional_sources.json")["layers"]
    provincial = read_json(DATA / "manifests/provincial_sources.json")["layers"]
    result = {}
    for key in ("water", "wetlands", "roads"):
        if key in requested:
            result[key] = {"sources": [source_record(key, additional[key])], "buffer_m": 0}
    if "roads" in result:
        s = result["roads"]["sources"][0]
        values = pyogrio.read_dataframe(s["path"], layer=s["layer"], columns=["ROAD_ELEMENT_TYPE"], read_geometry=False)
        counts = {str(k): int(v) for k, v in values["ROAD_ELEMENT_TYPE"].value_counts(dropna=False).items()}
        s["where"] = ROAD_WHERE
        s["filter_columns"] = ["ROAD_ELEMENT_TYPE"]
        s["evidence"].update(filter=ROAD_WHERE, attribute_value_counts=counts,
                             selected_features=int(physical_roads(values["ROAD_ELEMENT_TYPE"]).sum()))
    if "protected" in requested:
        result["protected"] = {"sources": [source_record(k, additional[k]) for k in
                                            ("protected", "provincial_parks", "conservation_reserves")], "buffer_m": 0}
    if "airports_wind_review6000" in requested:
        result["airports_wind_review6000"] = {"sources": [indexed_geojson("airports", provincial["airports"])], "buffer_m": 6000}
    if "agriculture_historic" in requested:
        result["agriculture_historic"] = {"sources": [agriculture_source()], "buffer_m": 0}
    if "building_review550" in requested or "odb_buildings" in requested:
        odb = odb_sources()
        if "building_review550" in requested:
            result["building_review550"] = {"sources": [source_record("building_symbols", additional["building_symbols"]),
                indexed_geojson("buildings", provincial["buildings"]), *odb], "buffer_m": 550,
                "odb_part_count": len(odb)}
        if "odb_buildings" in requested:
            if len(odb) != 3:
                raise ValueError(f"Need all three completed Ontario ODB parts before footprint mask: found {len(odb)}")
            result["odb_buildings"] = {"sources": odb, "buffer_m": 0, "interior": True}
    if "crown_context" in requested or "crown_restrictive_review" in requested:
        crown = read_json(DATA / "manifests/additional_crown.json")
        primary = indexed_geojson("clupa_primary", crown["layers"]["clupa_primary"], ["POLICY_IDENT"])
        if "crown_context" in requested:
            result["crown_context"] = {"sources": [primary], "buffer_m": 0}
        if "crown_restrictive_review" in requested:
            table_record = crown["policy_screening"]
            table_path = owned(table_record["path"])
            if sha256(table_path) != table_record["sha256"]:
                raise ValueError("Crown policy screening index hash mismatch")
            table = read_json(table_path)
            records = {r["policy_ident"]: r for r in table["records"] if r.get("policy_type") == "Primary"}
            ids = {i for i, r in records.items()
                   if r.get("disposition") in {"reported_no", "reported_maybe", "conflicting_or_duplicate_rows"}}
            attributes = pyogrio.read_dataframe(primary["path"], layer=primary["layer"],
                columns=["POLICY_IDENT"], read_geometry=False)
            geometry_ids = set(attributes["POLICY_IDENT"])
            missing_ids = geometry_ids - set(records)
            selected_ids = (ids & geometry_ids) | missing_ids
            restrictive = {**primary, "evidence": dict(primary["evidence"])}
            restrictive["where"] = "POLICY_IDENT IN (" + ",".join("'" + str(i).replace("'", "''") + "'" for i in sorted(selected_ids)) + ")" if selected_ids else "1=0"
            restrictive["filter_columns"] = ["POLICY_IDENT"]
            restrictive["evidence"].update(id="clupa_primary_restrictive", filter=restrictive["where"],
                selected_features=int(attributes["POLICY_IDENT"].isin(selected_ids).sum()),
                selected_policy_id_count=len(selected_ids), unmatched_policy_ids=sorted(ids-geometry_ids),
                mapped_identifiers_without_primary_policy_record=sorted(missing_ids),
                selected_disposition_counts=dict(Counter(records[i]["disposition"] if i in records else "missing_primary_policy_record" for i in attributes["POLICY_IDENT"] if i in selected_ids)),
                policy_index_path=relative(table_path), policy_index_sha256=table_record["sha256"],
                interpretation="Published commercial power No/Maybe, duplicate-row ambiguity, or mapped policy identifiers missing their primary policy record require review; this polygon is not verified Crown ownership or a blanket legal prohibition")
            overlay = indexed_geojson("clupa_overlay", crown["layers"]["clupa_overlay"])
            overlay["evidence"]["interpretation"] = "All mapped modifying overlays have unresolved project-specific energy-policy applicability; review only"
            result["crown_restrictive_review"] = {"sources": [restrictive, overlay], "buffer_m": 0}
    return result


def process_layer(name, definition, tile_size=256):
    stem = {"roads": "roads_physical_v2", "crown_restrictive_review": "crown_restrictive_review_policy_v2"}.get(name, name)
    destination = OUTPUT / (stem + ".tif")
    receipt_path = OUTPUT / (stem + ".json")
    grid_hash = sha256(PREPARED / "grid.json")
    inputs = [s["evidence"] for s in definition["sources"]]
    expected = {"algorithm": ALGORITHM, "grid_sha256": grid_hash, "source_inputs": inputs,
                "buffer_m": definition["buffer_m"], "interior": definition.get("interior", False)}
    if destination.exists():
        prior = read_json(receipt_path)
        if all(prior.get(k) == v for k, v in expected.items()) and sha256(destination) == prior["sha256"]:
            print("Reusing validated regional mask", name, flush=True)
            return prior
        raise ValueError(f"Completed prepared mask has different inputs; preserve it and choose a new version: {destination}")
    temporary = destination.with_suffix(".part.tif")
    if temporary.exists():
        raise FileExistsError(f"Interrupted prepared mask retained for inspection: {temporary}")
    started = time.monotonic()
    stats = Counter()
    source_stats = {s["evidence"]["id"]: Counter() for s in definition["sources"]}
    buffer_m = definition["buffer_m"]
    with rasterio.open(PREPARED / "ontario_mask.tif") as domain:
        profile = domain.profile.copy()
        bands = 2 if definition.get("interior") else 1
        profile.update(count=bands, dtype="uint8", nodata=None, compress="deflate", predictor=1,
                       tiled=True, blockxsize=256, blockysize=256)
        with rasterio.open(temporary, "w", **profile) as dst:
            for row in range(0, domain.height, tile_size):
                for col in range(0, domain.width, tile_size):
                    window = Window(col, row, min(tile_size, domain.width-col), min(tile_size, domain.height-row))
                    inside = domain.read(1, window=window) > 0
                    if not inside.any():
                        stats["outside_ontario_tiles_skipped"] += 1
                        continue
                    shape, transform = inside.shape, domain.window_transform(window)
                    bounds = window_bounds(window, domain.transform)
                    masks = np.zeros((bands, *shape), "uint8")
                    saturated = False
                    for source in definition["sources"]:
                        ss = source_stats[source["evidence"]["id"]]
                        bbox = expanded_source_bbox(bounds, domain.crs, source["crs"], buffer_m)
                        if not intersects_bounds(bbox, source["bounds"]):
                            ss["outside_source_extent_tiles"] += 1
                            continue
                        for frame in source_query_pages(source, bbox):
                            ss["nonempty_query_pages"] += 1
                            ss["feature_observations_including_tile_repeats"] += len(frame)
                            ss["largest_query_page_features"] = max(ss["largest_query_page_features"], len(frame))
                            for offset in range(0, len(frame), CHUNK_FEATURES):
                                chunk = frame.iloc[offset:offset+CHUNK_FEATURES].copy()
                                empty = chunk.geometry.isna() | chunk.geometry.is_empty
                                ss["empty_geometry_observations"] += int(empty.sum())
                                chunk = chunk[~empty].copy()
                                if chunk.empty:
                                    continue
                                invalid = ~chunk.geometry.is_valid
                                ss["source_invalid_geometry_observations_repaired_in_copy"] += int(invalid.sum())
                                if invalid.any():
                                    chunk.loc[invalid, "geometry"] = chunk.geometry[invalid].map(make_valid)
                                chunk = chunk.to_crs(domain.crs)
                                invalid = ~chunk.geometry.is_valid
                                ss["projected_invalid_geometry_observations_repaired_in_copy"] += int(invalid.sum())
                                if invalid.any():
                                    chunk.loc[invalid, "geometry"] = chunk.geometry[invalid].map(make_valid)
                                touched, interior = geometry_mask(chunk.geometry, shape, transform, buffer_m, bands == 2)
                                masks[0] |= touched
                                if bands == 2:
                                    masks[1] |= interior
                                # A binary union cannot change after every
                                # relevant cell is already one. This saves
                                # repeated buffers in dense urban tiles.
                                if bands == 1 and np.all(masks[0][inside]):
                                    saturated = True
                                    break
                            if saturated:
                                break
                        if saturated:
                            stats["saturated_tiles_short_circuited"] += 1
                            break
                    masks[:, ~inside] = 0
                    dst.write(masks, window=window)
                    stats["touched_cells"] += int(masks[0].sum())
                    if bands == 2:
                        stats["interior_cells"] += int(masks[1].sum())
                    stats["ontario_tiles_processed"] += 1
                    if stats["ontario_tiles_processed"] % 32 == 0:
                        print(f"{name}: {stats['ontario_tiles_processed']} Ontario tiles, {time.monotonic()-started:.1f}s", flush=True)
            dst.set_band_description(1, "mapped_feature_or_review_buffer_intersects_cell")
            if bands == 2:
                dst.set_band_description(2, "mapped_polygon_covers_cell_without_boundary_touch")
            dst.update_tags(algorithm=ALGORITHM, buffer_m=str(buffer_m),
                interpretation="Mapped evidence only; source absence is not field-verified absence; buffer is a study review proxy")
    temporary.replace(destination)
    limitations = ["250 m cells are regional screening units; a touched cell is not a feature footprint or parcel boundary.",
                   "Available publisher inventories may omit real-world features. Source-complete acquisition is not survey completeness."]
    if buffer_m:
        limitations += [f"{buffer_m:g} m projected-distance buffer is an explicit study review proxy, not a statutory setback or clearance.",
                        "Round buffer approximation is circumscribed to avoid missing the requested radius; maximum radial excess is radius*(sec(pi/64)-1)."]
    if name == "roads":
        limitations.append("Only ROAD ELEMENT records retained; ferry connections and virtual roads excluded. No road width or legal right-of-way inferred.")
    if name == "protected":
        limitations.append("Union records mapped conservation context. CPCAD categories, interim statuses and exceptions require legal review; union is not a universal prohibition.")
    if name == "agriculture_historic":
        limitations.append("Full 2018 Greater Golden Horseshoe product is regional historical context; current municipal agricultural designations remain unverified.")
    if name.startswith("crown_"):
        limitations.append("Crown land-use policy geography is not a current property-ownership map. No/Maybe policy rows and unresolved overlays are review flags, not blanket legal exclusions or proof of Crown tenure.")
    record = {**expected, "status": "ok", "path": relative(destination), "sha256": sha256(destination),
        "bands": {"touched": 1, **({"strict_interior": 2} if bands == 2 else {})},
        "prepared_utc": utc_now(), "runtime_seconds": round(time.monotonic()-started, 3),
        "tile_size": tile_size, "projection_crs": profile["crs"].to_string(),
        "coverage": {"all_ontario_grid_tiles_processed": True, "available_native_sources_complete": True,
                     "real_world_feature_completeness": False, "legal_clearance": False},
        "source_processing": {k: dict(v) for k, v in source_stats.items()}, **dict(stats), "limitations": limitations}
    write_json(receipt_path, record)
    print(f"READY {name}: {record['touched_cells']:,} touched cells in {record['runtime_seconds']:.1f}s", flush=True)
    return record


def audit_masks():
    manifest = read_json(MANIFEST)
    audit = {"checked_utc": utc_now(), "manifest_sha256": sha256(MANIFEST), "layers": {}, "errors": []}
    if manifest["grid_sha256"] != sha256(PREPARED / "grid.json"):
        audit["errors"].append("Grid manifest changed")
    with rasterio.open(PREPARED / "ontario_mask.tif") as domain:
        for name in MASK_NAMES:
            if name not in manifest["layers"]:
                audit["errors"].append(f"Missing required prepared mask: {name}")
                continue
            record = manifest["layers"][name]
            path = owned(record["path"])
            if sha256(path) != record["sha256"]:
                audit["errors"].append(f"Prepared mask hash mismatch: {name}")
            totals = Counter()
            with rasterio.open(path) as source:
                if (source.shape != domain.shape or source.transform != domain.transform
                        or source.crs != domain.crs or set(source.dtypes) != {"uint8"}):
                    audit["errors"].append(f"Prepared mask grid/dtype mismatch: {name}")
                for _, window in domain.block_windows(1):
                    inside = domain.read(1, window=window) > 0
                    value = source.read(window=window)
                    totals["touched_cells"] += int(np.count_nonzero(value[0]))
                    totals["nonbinary_values"] += int(np.count_nonzero(value > 1))
                    totals["outside_ontario_positive_cells"] += int(np.count_nonzero(value[:, ~inside]))
                    if source.count == 2:
                        totals["interior_cells"] += int(np.count_nonzero(value[1]))
                        totals["interior_without_touch"] += int(np.count_nonzero((value[1] > 0) & (value[0] == 0)))
            for key in ("touched_cells", "interior_cells"):
                if totals[key] != record.get(key, 0):
                    audit["errors"].append(f"Prepared mask count mismatch: {name}/{key}")
            if any(totals[k] for k in ("nonbinary_values", "outside_ontario_positive_cells", "interior_without_touch")):
                audit["errors"].append(f"Prepared mask values invalid: {name}")
            audit["layers"][name] = dict(totals)
    if not audit["errors"]:
        with rasterio.open(owned(manifest["layers"]["odb_buildings"]["path"])) as footprints, rasterio.open(owned(manifest["layers"]["building_review550"]["path"])) as review:
            missing = 0
            for _, window in footprints.block_windows(1):
                missing += int(np.count_nonzero((footprints.read(1, window=window) > 0) & (review.read(1, window=window) == 0)))
            audit["odb_footprint_cells_outside_building_review"] = missing
            if missing:
                audit["errors"].append("ODB footprint cells missing from 550 m building review")
    audit["status"] = "failed" if audit["errors"] else "ok"
    write_json(OUTPUT / "integrity_audit.json", audit)
    print(json.dumps(audit, indent=2))
    if audit["errors"]:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layers", nargs="+", choices=MASK_NAMES, default=MASK_NAMES)
    parser.add_argument("--tile-size", type=int, default=256)
    parser.add_argument("--no-manifest", action="store_true", help="Prepare isolated mask receipts without concurrent manifest writes")
    parser.add_argument("--audit", action="store_true", help="Check every completed mask's hash, alignment, values and counts offline")
    args = parser.parse_args()
    if args.audit:
        audit_masks()
        return
    if args.tile_size <= 0:
        parser.error("tile size must be positive")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    specs = definitions(args.layers)
    manifest = read_json(MANIFEST) if MANIFEST.exists() else {"schema_version": 1, "algorithm": ALGORITHM, "layers": {}}
    manifest.update(grid_sha256=sha256(PREPARED / "grid.json"), prepared_utc=utc_now(),
                    interpretation="Unranked mapped evidence. No absence, legal clearance, scoring or statutory setback inference.")
    for name in args.layers:
        manifest["layers"][name] = process_layer(name, specs[name], args.tile_size)
        if not args.no_manifest:
            write_json(MANIFEST, manifest)
    print("Isolated mask receipts saved" if args.no_manifest else "Manifest saved " + relative(MANIFEST), flush=True)


if __name__ == "__main__":
    main()
