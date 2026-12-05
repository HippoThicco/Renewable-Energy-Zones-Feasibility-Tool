"""Validate saved public inputs and prepare a common, metric pilot grid offline.

Run from the project root: python -B tools/screening/prepare.py
Raw downloads and the existing viewer are never modified. Coverage here measures
retrieval/raster availability, not completeness of a publisher's field inventory.
"""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
import sys

import geopandas as gpd
import numpy as np
from pyproj import Transformer
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.windows import from_bounds as window_from_bounds, Window
from shapely import make_valid
from shapely.geometry import box, mapping
from shapely.ops import transform as transform_geometry

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, ROOT, check_map_unchanged, owned, read_json, relative, sha256, utc_now, write_json


def grid_for(pilot, region_wgs84=None):
    crs = pilot["crs"]
    project = Transformer.from_crs(4326, crs, always_xy=True).transform
    # Densify geographic edges so the projected mask follows the rectangle.
    geographic_region = box(*pilot["bbox_wgs84"])
    if region_wgs84 is not None:
        geographic_region = geographic_region.intersection(region_wgs84)
    if geographic_region.is_empty:
        raise ValueError("Pilot boundary is empty")
    region = transform_geometry(project, geographic_region.segmentize(0.01))
    size = pilot["cell_size_m"]
    west, south, east, north = region.bounds
    west, south = math.floor(west / size) * size, math.floor(south / size) * size
    east, north = math.ceil(east / size) * size, math.ceil(north / size) * size
    transform = from_origin(west, north, size, size)
    width, height = round((east - west) / size), round((north - south) / size)
    mask = geometry_mask([mapping(region)], out_shape=(height, width), transform=transform, invert=True)
    return {"crs": crs, "cell_size_m": size, "width": width, "height": height,
            "transform": list(transform)[:6], "bounds": [west, south, east, north],
            "region": mapping(region), "pilot_cells": int(mask.sum()),
            "pilot_area_km2": float(region.area / 1e6)}, mask


def validate_input(record, field):
    path = owned(record[field])
    if not path.is_file():
        raise ValueError(f"Missing saved source: {path}")
    digest = sha256(path)
    if record.get("sha256") and digest != record["sha256"]:
        raise ValueError(f"Saved source hash differs from acquisition manifest: {path.name}")
    if not record.get("license") and not record.get("licence"):
        raise ValueError(f"Missing public licence: {path.name}")
    return path, digest


def prepare_vector(layer, record, target, pilot):
    path, digest = validate_input(record, "geojson")
    raw = gpd.read_file(path)
    if raw.crs is None:
        raise ValueError(f"{layer}: source CRS missing")
    original_count = len(raw)
    if record.get("feature_count") is not None and original_count != record["feature_count"]:
        raise ValueError(f"{layer}: feature count differs from acquisition manifest")
    raw["source_record_index"] = np.arange(len(raw))
    query_bounds = pilot.get("vector_halo_bbox_wgs84", [-81.15, 43.30, -79.60, 44.70])
    halo = gpd.GeoSeries([box(*query_bounds)], crs=4326).to_crs(raw.crs).iloc[0]
    raw = raw[raw.geometry.notna() & ~raw.geometry.is_empty].copy()
    raw = raw.loc[raw.geometry.intersects(halo)].copy()
    invalid = ~raw.geometry.is_valid
    invalid_count = int(invalid.sum())
    if invalid_count:
        raw.loc[invalid, "geometry"] = make_valid(raw.loc[invalid].geometry.to_numpy())
    # Clip only the prepared copy, preserving every original source response.
    raw.geometry = raw.geometry.intersection(halo)
    raw = raw[~raw.geometry.is_empty].to_crs(pilot["crs"])
    invalid_projected = ~raw.geometry.is_valid
    if invalid_projected.any():
        raw.loc[invalid_projected, "geometry"] = make_valid(raw.loc[invalid_projected].geometry.to_numpy())
    if not raw.geometry.is_valid.all():
        raise ValueError(f"{layer}: unrepaired geometry remains")
    destination = target / "vectors" / f"{layer}.gpkg"
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Rebuild only our generated analysis file.
    if destination.exists():
        destination.unlink()
    raw.to_file(destination, layer=layer, driver="GPKG", engine="pyogrio")
    return {"status": "ok", "path": relative(destination), "sha256": sha256(destination),
            "source_sha256": digest, "raw_feature_count": original_count,
            "feature_count": len(raw), "invalid_source_geometries_repaired": invalid_count,
            "invalid_projected_geometries_repaired": int(invalid_projected.sum()),
            "crs": str(raw.crs), "columns": [c for c in raw.columns if c != "geometry"],
            "geometry_types": sorted(set(raw.geom_type)), "scope": record.get("scope"),
            "query_bbox": record.get("query_bbox"), "limitations": record.get("limitations", []),
            "source_url": record.get("source_url"), "license": record.get("license", record.get("licence"))}


def prepare_raster(layer, record, target, grid, mask, rules=None):
    path, digest = validate_input(record, "raster")
    transform = rasterio.Affine(*grid["transform"])
    result = np.full(mask.shape, np.nan, dtype="float32")
    resampling = {"wind": Resampling.bilinear, "solar": Resampling.nearest,
                  "crop_cover": Resampling.mode, "slope": Resampling.max}[layer]
    auxiliary = {}
    with rasterio.open(path) as source:
        if source.crs is None:
            raise ValueError(f"{layer}: raster source CRS missing")
        band = int(record.get("band", 1))
        if source.count < band:
            raise ValueError(f"{layer}: raster band {band} unavailable")
        source_resolution = [abs(v) for v in source.res]
        source_crs = str(source.crs)
        reproject(source=rasterio.band(source, band), destination=result,
                  src_nodata=source.nodata, dst_transform=transform, dst_crs=grid["crs"],
                  dst_nodata=np.nan, resampling=resampling, num_threads=2)
        if layer == "crop_cover" and rules:
            # Mode is appropriate for a preference score, but can erase narrow
            # water/wetland/occupied patches. Preserve these with separate ANY
            # native-pixel masks, and preserve any unknown class the same way.
            bounds = transform_bounds(grid["crs"], source.crs, *grid["bounds"], densify_pts=21)
            window = window_from_bounds(*bounds, source.transform)
            col, row = math.floor(window.col_off) - 2, math.floor(window.row_off) - 2
            window = Window(col, row, math.ceil(window.width) + 4, math.ceil(window.height) + 4)
            native = source.read(band, window=window, boundless=True, fill_value=0)
            known_codes = [int(key) for key in rules["landcover"]["labels"] if int(key) not in rules["landcover"]["unknown_codes"]]
            native_masks = {
                "crop_physical_mask": np.isin(native, rules["landcover"]["physical_exclusion_codes"]),
                "crop_unknown_mask": ~np.isin(native, known_codes),
            }
            for name, source_mask in native_masks.items():
                projected = np.full(mask.shape, np.nan, dtype="float32")
                reproject(source=source_mask.astype("float32"), destination=projected,
                          src_transform=source.window_transform(window), src_crs=source.crs,
                          dst_transform=transform, dst_crs=grid["crs"], dst_nodata=np.nan,
                          resampling=Resampling.max)
                projected[~mask] = np.nan
                mask_path = target / "rasters" / f"{name}.tif"
                mask_path.parent.mkdir(parents=True, exist_ok=True)
                with rasterio.open(mask_path, "w", driver="GTiff", width=grid["width"], height=grid["height"],
                                   count=1, dtype="float32", crs=grid["crs"], transform=transform,
                                   nodata=np.nan, compress="deflate", predictor=3) as out:
                    out.write(projected, 1)
                    out.update_tags(source_sha256=digest, resampling="max", meaning=name)
                auxiliary[name] = {"path": relative(mask_path), "sha256": sha256(mask_path),
                                   "resampling": "max", "flagged_cells": int(np.count_nonzero(projected == 1))}
    if layer == "crop_cover":
        result[result <= 0] = np.nan
        good = result[np.isfinite(result)]
        if np.any(good != np.round(good)):
            raise ValueError("Crop input is not an integer classification raster")
    if layer == "slope" and np.any((result[np.isfinite(result)] < 0) | (result[np.isfinite(result)] > 90)):
        raise ValueError("Slope outside 0–90 degrees; check source units")
    if layer in {"wind", "solar"}:
        good = result[np.isfinite(result)]
        if np.any(good < 0) or np.any(good > (50 if layer == "wind" else 15)):
            raise ValueError(f"Unexpected {layer} values; check units and band")
    result[~mask] = np.nan
    destination = target / "rasters" / f"{layer}.tif"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(destination, "w", driver="GTiff", width=grid["width"], height=grid["height"],
                       count=1, dtype="float32", crs=grid["crs"], transform=transform,
                       nodata=np.nan, compress="deflate", predictor=3) as output:
        output.write(result, 1)
        output.update_tags(source_sha256=digest, layer=layer, units=record.get("units", ""),
                           resampling=resampling.name, status="regional_screening_only")
    values = result[mask & np.isfinite(result)]
    return {"status": "ok", "path": relative(destination), "sha256": sha256(destination),
            "source_sha256": digest, "source_crs": source_crs, "source_resolution": source_resolution,
            "resampling": resampling.name, "units": record.get("units"),
            "auxiliary": auxiliary,
            "valid_pilot_cells": len(values), "coverage_fraction": float(len(values) / mask.sum()),
            "minimum": float(values.min()) if len(values) else None,
            "maximum": float(values.max()) if len(values) else None,
            "mean": float(values.mean()) if len(values) else None,
            "categories": [int(v) for v in np.unique(values)] if layer == "crop_cover" else None,
            "limitations": record.get("limitations", []),
            "source_url": record.get("source_url"), "license": record.get("license", record.get("licence"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", type=Path, default=DATA / "config" / "pilot_rules.json")
    parser.add_argument("--output", type=Path, default=DATA / "prepared" / "wellington_dufferin")
    args = parser.parse_args()
    rules = read_json(args.rules)
    region = None
    jurisdiction = rules["pilot"].get("jurisdiction_filter")
    if jurisdiction:
        source = read_json(DATA / "manifests" / "vectors.json")["layers"][jurisdiction["layer"]]
        if source.get("status") != "ok":
            raise ValueError("Municipal boundary is required to define this pilot")
        boundary = gpd.read_file(validate_input(source, "geojson")[0], bbox=tuple(rules["pilot"]["bbox_wgs84"])).to_crs(4326)
        keep = boundary[jurisdiction["field"]].fillna("").str.contains(
            "|".join(jurisdiction["contains"]), case=False, regex=True)
        if "MUNICIPAL_AREA_EXTENT_TYPE" in boundary.columns:
            keep &= boundary["MUNICIPAL_AREA_EXTENT_TYPE"].fillna("").str.lower() != "water"
        selected_boundary = boundary.loc[keep].geometry.make_valid()
        region = selected_boundary.union_all()
    grid, mask = grid_for(rules["pilot"], region)
    output = args.output.resolve()
    if not output.is_relative_to((DATA / "prepared").resolve()):
        raise ValueError("Prepared output must stay under data/screening/prepared")
    output.mkdir(parents=True, exist_ok=True)
    prior_path = output / "preparation.json"
    prior = read_json(prior_path) if prior_path.exists() else {}
    code_digest = sha256(Path(__file__))
    reuse = prior.get("rules_sha256") == sha256(args.rules) and prior.get("preparer_sha256") == code_digest
    report = {"prepared_utc": utc_now(), "rules_sha256": sha256(args.rules), "grid": grid,
              "preparer_sha256": code_digest,
              "layers": {}, "errors": {}, "map": check_map_unchanged(),
              "coverage_note": "Successful retrieval is not proof that every real-world feature is mapped."}
    for kind, preparer in [("vectors", prepare_vector), ("rasters", prepare_raster)]:
        manifest = DATA / "manifests" / f"{kind}.json"
        if not manifest.is_file():
            raise ValueError(f"Download manifest missing: {manifest}")
        for layer, record in read_json(manifest)["layers"].items():
            if record.get("status") != "ok":
                report["layers"][layer] = {"status": "unavailable", "details": record}
                print(layer, "unavailable", flush=True)
                continue
            try:
                previous = prior.get("layers", {}).get(layer, {})
                if reuse and previous.get("status") == "ok":
                    field = "geojson" if kind == "vectors" else "raster"
                    _, source_digest = validate_input(record, field)
                    auxiliary = previous.get("auxiliary", {})
                    if (source_digest == previous.get("source_sha256")
                            and owned(previous["path"]).exists()
                            and sha256(owned(previous["path"])) == previous["sha256"]
                            and all(owned(x["path"]).exists() and sha256(owned(x["path"])) == x["sha256"] for x in auxiliary.values())):
                        report["layers"][layer] = previous
                        print(layer, "verified cached preparation", flush=True)
                        continue
                if kind == "vectors":
                    prepared = preparer(layer, record, output, rules["pilot"])
                else:
                    if layer not in {"wind", "solar", "crop_cover", "slope"}:
                        continue
                    prepared = preparer(layer, record, output, grid, mask, rules)
                report["layers"][layer] = prepared
                print(layer, prepared.get("feature_count", prepared.get("coverage_fraction")), flush=True)
            except Exception as exc:
                report["errors"][layer] = f"{type(exc).__name__}: {exc}"
                report["layers"][layer] = {"status": "unavailable", "error": str(exc)}
                print(layer, "ERROR", str(exc), flush=True)
            write_json(output / "preparation.json", report)
    expected = {x["id"] for x in read_json(ROOT / "data" / "catalogue.json")["layers"]}
    for missing in expected - set(report["layers"]):
        report["layers"][missing] = {"status": "unavailable", "error": "No acquisition entry"}
    report["map"] = check_map_unchanged()
    write_json(output / "preparation.json", report)
    catalogue = {item["id"]: item for item in read_json(ROOT / "data" / "catalogue.json")["layers"]}
    acquisitions = {}
    for kind in ["vectors", "rasters"]:
        acquisitions.update(read_json(DATA / "manifests" / f"{kind}.json")["layers"])
    with (output / "Data Inventory.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        fields = ["layer", "title", "status", "publisher", "source_url", "licence", "retrieved_utc", "scope",
                  "source_sha256", "prepared_sha256", "prepared_features", "raster_coverage_fraction", "known_vintage", "limitations"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for layer, description in catalogue.items():
            source, item = acquisitions.get(layer, {}), report["layers"][layer]
            writer.writerow({"layer": layer, "title": description["title"], "status": item["status"],
                             "publisher": description.get("publisher", ""), "source_url": source.get("source_url", description.get("source", "")),
                             "licence": source.get("license", source.get("licence", "")), "retrieved_utc": source.get("retrieved_utc", ""),
                             "scope": source.get("scope", ""), "source_sha256": item.get("source_sha256", ""),
                             "prepared_sha256": item.get("sha256", ""), "prepared_features": item.get("feature_count", ""),
                             "raster_coverage_fraction": item.get("coverage_fraction", ""),
                             "known_vintage": description.get("vintage", "2018 GGH release" if layer == "agricultural_land_base" else "See publisher metadata; retrieval date is not survey date"),
                             "limitations": "; ".join(str(x) for x in source.get("limitations", []))})
    print("Prepared:", relative(output / "preparation.json"), flush=True)
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
