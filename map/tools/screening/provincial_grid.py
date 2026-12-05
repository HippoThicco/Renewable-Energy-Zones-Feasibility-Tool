"""Prepare an unscored Ontario grid with source coverage and native cover evidence.

The retained AAFC raster covers southern Ontario, not the whole province. Every
Ontario cell outside that source remains unknown. Fraction/any-presence outputs
are evidence indicators, never a declaration that a whole cell is unavailable.
"""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
import sys
import time

import geopandas as gpd
import numpy as np
import pyogrio
from affine import Affine
from pyproj import CRS
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.windows import Window, bounds as window_bounds, from_bounds
from shapely import get_coordinates, make_valid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, owned, read_json, relative, sha256, utc_now, write_json

OUTPUT = ROOT / "data/screening/prepared/ontario_siting"
FRACTIONS = ["source_extent_fraction", "known_class_fraction", "unknown_class_fraction",
             "water_fraction", "occupied_fraction", "wetland_peatland_fraction"]
FLAGS = ["water_any", "occupied_any", "wetland_peatland_any", "unknown_any"]
MASKS = ["ontario_touched", "ontario_centre_inside", "ontario_boundary_edge"]
CLASS_GROUPS = {"water": [20], "occupied": [34, 35], "wetland_peatland": [80, 85]}


def aligned_grid(bounds, resolution=250):
    """Align the complete adopted province envelope outward to metric cell edges."""
    if resolution <= 0:
        raise ValueError("Resolution must be positive")
    west, south, east, north = bounds
    west, south = math.floor(west / resolution) * resolution, math.floor(south / resolution) * resolution
    east, north = math.ceil(east / resolution) * resolution, math.ceil(north / resolution) * resolution
    width, height = round((east - west) / resolution), round((north - south) / resolution)
    return {"width": width, "height": height, "bounds": [west, south, east, north],
            "transform": from_origin(west, north, resolution, resolution), "resolution_m": resolution}


def read_class_lookup(path):
    with Path(path).open(encoding="cp1252", newline="") as stream:
        return {int(row["Code"]): row["Label"].strip() for row in csv.DictReader(stream)}


def class_known_table(labels):
    known = np.zeros(256, dtype="uint8")
    for value in labels:
        if value not in (0, 10):
            known[int(value)] = 1
    return known


def native_window(dataset, dst_transform, dst_shape, dst_crs):
    """Read complete native pixels around the target tile; outside source is zero.

    Boundless padding is essential: otherwise GDAL's average can normalize a
    partially covered target cell to 100% known by dropping the missing portion.
    """
    height, width = dst_shape
    dst_bounds = window_bounds(Window(0, 0, width, height), dst_transform)
    src_bounds = transform_bounds(dst_crs, dataset.crs, *dst_bounds, densify_pts=21)
    if (src_bounds[2] <= dataset.bounds.left or src_bounds[0] >= dataset.bounds.right or
            src_bounds[3] <= dataset.bounds.bottom or src_bounds[1] >= dataset.bounds.top):
        return None
    fractional = from_bounds(*src_bounds, transform=dataset.transform)
    col0, row0 = math.floor(fractional.col_off) - 2, math.floor(fractional.row_off) - 2
    col1 = math.ceil(fractional.col_off + fractional.width) + 2
    row1 = math.ceil(fractional.row_off + fractional.height) + 2
    window = Window(col0, row0, col1 - col0, row1 - row0)
    native = dataset.read(1, window=window, boundless=True, fill_value=0)
    rows = np.arange(row0, row1)
    cols = np.arange(col0, col1)
    extent = ((rows[:, None] >= 0) & (rows[:, None] < dataset.height) &
              (cols[None, :] >= 0) & (cols[None, :] < dataset.width)).astype("uint8")
    if dataset.nodata is not None:
        native[native == dataset.nodata] = 0
    return native, extent, dataset.window_transform(window)


def summarize_tile(dataset, dst_transform, dst_shape, dst_crs, known_table):
    """Native binary-indicator area averages; no class-mode or preference score."""
    height, width = dst_shape
    fractions = np.zeros((len(FRACTIONS), height, width), dtype="float32")
    fractions[2] = 1  # Default outside source / no valid classification is unknown.
    original = native_window(dataset, dst_transform, dst_shape, dst_crs)
    if original is not None:
        native, extent, transform = original
        known = known_table[native]
        known[extent == 0] = 0
        for band in range(len(FRACTIONS)):
            if band == 0:
                indicator = extent
            elif band == 1:
                indicator = known
            elif band == 2:
                indicator = 1 - known
            else:
                codes = list(CLASS_GROUPS.values())[band - 3]
                indicator = np.isin(native, codes).astype("uint8")
                indicator[extent == 0] = 0
            reproject(source=indicator, destination=fractions[band], src_transform=transform,
                      src_crs=dataset.crs, dst_transform=dst_transform, dst_crs=dst_crs,
                      src_nodata=None, dst_nodata=None, resampling=Resampling.average,
                      num_threads=1, warp_mem_limit=64, init_dest_nodata=False)
        np.clip(fractions, 0, 1, out=fractions)
        if not np.allclose(fractions[1] + fractions[2], 1, atol=1e-5):
            raise ValueError("Known + unknown fraction must equal one over the full cell")
    flags = np.stack([fractions[3] > 0, fractions[4] > 0, fractions[5] > 0,
                      fractions[2] > 0]).astype("uint8")
    return fractions, flags


def profile(grid, crs, count, dtype, nodata=None):
    result = {"driver": "GTiff", "width": grid["width"], "height": grid["height"],
              "transform": grid["transform"], "crs": crs, "count": count, "dtype": dtype,
              "tiled": True, "blockxsize": 256, "blockysize": 256, "compress": "DEFLATE",
              "zlevel": 6, "BIGTIFF": "IF_SAFER", "nodata": nodata}
    if dtype == "float32":
        result["predictor"] = 3
    return result


def conservative_boundary_mask(boundaries, shape, transform):
    """Mark both closed cells at exact grid-line/corner boundary contacts.

    GDAL's line rasterizer sometimes assigns a line on a cell edge to only one
    side. Four transform shifts of1e-8 pixel (2.5micrometres at250m) handle edge
    ties; exact vertex/grid-corner contacts are then assigned to all four cells.
    This is numeric contact handling, not a physical setback or cell dilation.
    Inputs are boundary LINE geometries, not filled polygons.
    """
    boundaries = [g for g in boundaries if g is not None and not g.is_empty]
    result = np.zeros(shape, dtype="uint8")
    if not boundaries:
        return result
    epsilon = max(abs(transform.a), abs(transform.e)) * 1e-8
    for dx, dy in [(-epsilon, -epsilon), (-epsilon, epsilon),
                   (epsilon, -epsilon), (epsilon, epsilon)]:
        shifted = Affine(transform.a, transform.b, transform.c + dx,
                         transform.d, transform.e, transform.f + dy)
        result |= rasterize(((g, 1) for g in boundaries), out_shape=shape,
                            transform=shifted, all_touched=True, dtype="uint8")
    # The line rasterizer can omit a final ring endpoint, even after the shifts.
    coordinates = get_coordinates(boundaries)
    inverse = ~transform
    col = inverse.a * coordinates[:, 0] + inverse.b * coordinates[:, 1] + inverse.c
    row = inverse.d * coordinates[:, 0] + inverse.e * coordinates[:, 1] + inverse.f
    at_corner = (np.abs(col - np.rint(col)) <= 2e-8) & (np.abs(row - np.rint(row)) <= 2e-8)
    cols, rows = np.rint(col[at_corner]).astype("int64"), np.rint(row[at_corner]).astype("int64")
    for dx, dy in [(-1, -1), (-1, 0), (0, -1), (0, 0)]:
        rr, cc = rows + dy, cols + dx
        valid = (rr >= 0) & (rr < shape[0]) & (cc >= 0) & (cc < shape[1])
        result[rr[valid], cc[valid]] = 1
    return result


def write_ontario_mask(path, frame, grid, crs):
    temporary = path.with_suffix(".part.tif")
    stats = {}
    with rasterio.open(temporary, "w", **profile(grid, crs, 3, "uint8")) as dst:
        for band, name in enumerate(MASKS, 1):
            geometry = frame.geometry.boundary if band == 3 else frame.geometry
            if band == 3:
                values = conservative_boundary_mask(geometry, (grid["height"], grid["width"]), grid["transform"])
            else:
                values = rasterize(((g, 1) for g in geometry), out_shape=(grid["height"], grid["width"]),
                                   transform=grid["transform"], fill=0, all_touched=band != 2, dtype="uint8")
            dst.write(values, band)
            dst.set_band_description(band, name)
            stats[name] = int(np.count_nonzero(values))
        dst.update_tags(interpretation="Touched cells define a display/analysis envelope; boundary-edge cells are mixed and cannot be interpreted as full provincial land cells.")
    temporary.replace(path)
    return stats


def write_crop_evidence(source, mask_path, output, grid, crs, known_table, tile_size=256):
    fraction_path = output / "crop_fractions.tif"
    flag_path = output / "crop_flags.tif"
    frac_temp, flag_temp = fraction_path.with_suffix(".part.tif"), flag_path.with_suffix(".part.tif")
    sums = np.zeros(len(FRACTIONS), dtype="float64")
    counts = np.zeros(len(FLAGS), dtype="int64")
    tiles = math.ceil(grid["width"] / tile_size) * math.ceil(grid["height"] / tile_size)
    done, in_province, complete_cells = 0, 0, 0
    started = time.monotonic()
    with rasterio.open(source) as src, rasterio.open(mask_path) as mask, \
            rasterio.open(frac_temp, "w", **profile(grid, crs, len(FRACTIONS), "float32", float("nan"))) as fraction, \
            rasterio.open(flag_temp, "w", **profile(grid, crs, len(FLAGS), "uint8", 255)) as flag:
        for i, name in enumerate(FRACTIONS, 1):
            fraction.set_band_description(i, name)
        for i, name in enumerate(FLAGS, 1):
            flag.set_band_description(i, name)
        for row in range(0, grid["height"], tile_size):
            for col in range(0, grid["width"], tile_size):
                window = Window(col, row, min(tile_size, grid["width"] - col), min(tile_size, grid["height"] - row))
                inside = mask.read(1, window=window).astype(bool)
                if inside.any():
                    f, b = summarize_tile(src, fraction.window_transform(window), inside.shape, crs, known_table)
                    sums += np.sum(f[:, inside], axis=1, dtype="float64")
                    counts += np.sum(b[:, inside], axis=1, dtype="int64")
                    in_province += int(inside.sum())
                    complete_cells += int(np.count_nonzero((f[1] >= 1 - 1e-7) & inside))
                    f[:, ~inside], b[:, ~inside] = np.nan, 255
                else:
                    f = np.full((len(FRACTIONS), *inside.shape), np.nan, dtype="float32")
                    b = np.full((len(FLAGS), *inside.shape), 255, dtype="uint8")
                fraction.write(f, window=window)
                flag.write(b, window=window)
                done += 1
                if done % 50 == 0 or done == tiles:
                    print(f"Crop evidence {done}/{tiles} tiles; elapsed {time.monotonic() - started:.1f}s", flush=True)
        fraction.update_tags(units="fraction_of_full_grid_cell", resampling="area-weighted average of native binary indicators; source codes never numerically interpolated",
                             denominator="Full 250 m cell, including portions outside the adopted Ontario boundary. Inspect boundary-edge flag.")
        flag.update_tags(units="binary_presence", interpretation="Any positive native source-class fraction; minority preserved; 255 outside the Ontario touched-cell envelope. Presence does not mean the whole cell is occupied.")
    frac_temp.replace(fraction_path)
    flag_temp.replace(flag_path)
    return {"ontario_touched_cells": in_province, "fully_known_cover_cells": complete_cells,
            "fraction_sums_in_full_cell_equivalents": dict(zip(FRACTIONS, sums.tolist())),
            "any_presence_cell_counts": dict(zip(FLAGS, counts.tolist())), "tiles": tiles,
            "runtime_seconds": round(time.monotonic() - started, 2)}


def file_record(path):
    return {"path": relative(path), "sha256": sha256(path), "bytes": path.stat().st_size}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundary-manifest", type=Path, default=ROOT / "data/screening/manifests/provincial_sources.json")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--resolution", type=int, default=250)
    parser.add_argument("--tile-size", type=int, default=256)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to((ROOT / "data/screening/prepared/ontario_siting").resolve()):
        raise ValueError("Output must stay in the separate provincial prepared directory")
    if args.resolution != 250:
        raise ValueError("This admitted provincial run uses 250 m; revise and document before changing it")
    raster_record = read_json(ROOT / "data/screening/manifests/rasters.json")["layers"]["crop_cover"]
    boundary_record = read_json(args.boundary_manifest)["layers"]["ontario_boundary"]
    source = owned(raster_record["raster"])
    boundary = owned(boundary_record.get("geojson") or boundary_record.get("path") or boundary_record["file"])
    lookup = owned(raster_record["class_lookup"]["file"])
    inputs = [(source, raster_record["sha256"]), (boundary, boundary_record["sha256"]),
              (lookup, raster_record["class_lookup"]["sha256"])]
    for path, expected in inputs:
        if sha256(path) != expected:
            raise ValueError(f"Admitted source hash mismatch: {relative(path)}")
    manifest_path = output / "preparation.json"
    if manifest_path.exists() and not args.force:
        saved = read_json(manifest_path)
        source_changed = (saved["source_raster"]["sha256"] != raster_record["sha256"] or
                          saved["source_boundary"]["sha256"] != boundary_record["sha256"] or
                          saved["source_lookup"]["sha256"] != raster_record["class_lookup"]["sha256"])
        if source_changed:
            raise ValueError("Admitted sources changed; explicitly use --force after reviewing")
        if saved.get("generator_sha256") != sha256(Path(__file__)):
            raise ValueError("Generator changed; explicitly use --force after reviewing")
        for record in saved["files"].values():
            if sha256(owned(record["path"])) != record["sha256"]:
                raise ValueError("Prepared file changed; explicitly use --force after reviewing")
        print("Verified existing provincial preparation", relative(manifest_path))
        return
    output.mkdir(parents=True, exist_ok=True)
    with rasterio.open(source) as src:
        crs = src.crs
        native_metadata = {"crs": src.crs.to_string(), "crs_wkt": src.crs.to_wkt(), "bounds": list(src.bounds),
                           "bounds4326": list(transform_bounds(src.crs, 4326, *src.bounds, densify_pts=101)),
                           "width": src.width, "height": src.height, "resolution": list(src.res)}
    pycrs = CRS.from_wkt(crs.to_wkt())
    if pycrs.coordinate_operation.method_name != "Albers Equal Area":
        raise ValueError("Expected source Albers Equal Area CRS")
    # The detailed province is one62MB feature; GDAL's default object limit is smaller.
    previous_limit = pyogrio.get_gdal_config_option("OGR_GEOJSON_MAX_OBJ_SIZE")
    pyogrio.set_gdal_config_options({"OGR_GEOJSON_MAX_OBJ_SIZE": 0})
    try:
        frame = gpd.read_file(boundary).to_crs(crs)
    finally:
        pyogrio.set_gdal_config_options({"OGR_GEOJSON_MAX_OBJ_SIZE": previous_limit})
    before_area = float(frame.geometry.area.sum())
    repairs = int((~frame.is_valid).sum())
    if repairs:
        frame.geometry = frame.geometry.map(make_valid)
    if frame.empty or frame.geometry.is_empty.any() or not frame.is_valid.all():
        raise ValueError("Boundary cannot define a valid provincial envelope")
    grid = aligned_grid(frame.total_bounds, args.resolution)
    print(f"Provincial grid {grid['width']} x {grid['height']} = {grid['width'] * grid['height']:,} cells; {crs}; 250 m", flush=True)
    projected_boundary = output / "ontario_boundary.gpkg"
    boundary_temp = output / "ontario_boundary.part.gpkg"
    if boundary_temp.exists():
        boundary_temp.unlink()
    frame.to_file(boundary_temp, layer="ontario_boundary", driver="GPKG", index=False)
    boundary_temp.replace(projected_boundary)
    labels = read_class_lookup(lookup)
    with rasterio.Env(GDAL_CACHEMAX=128 * 1024 * 1024):
        mask_stats = write_ontario_mask(output / "ontario_mask.tif", frame, grid, crs)
        crop_stats = write_crop_evidence(source, output / "ontario_mask.tif", output, grid, crs,
                                         class_known_table(labels), args.tile_size)
    grid_json = {**grid, "transform": list(grid["transform"])[:6], "crs": crs.to_string(), "crs_wkt": crs.to_wkt(),
                 "cell_area_m2": args.resolution ** 2, "area_basis": "Albers equal-area projected full cell",
                 "boundary_path": relative(projected_boundary), "geometry_scope": boundary_record.get("coverage", boundary_record.get("scope")),
                 "mask_bands": {name: i + 1 for i, name in enumerate(MASKS)},
                 "fraction_bands": {name: i + 1 for i, name in enumerate(FRACTIONS)},
                 "flag_bands": {name: i + 1 for i, name in enumerate(FLAGS)}}
    write_json(output / "grid.json", grid_json)
    readme = """# Ontario siting evidence grid — 250 m

This preparation contains no score, ranking, resource, slope, road-distance or
grid-distance gate. It is evidence for the separate siting-matrix execution.

The adopted independent public Ontario boundary includes territory outside
municipal coverage. `ontario_boundary.gpkg` is the unsimplified boundary projected
to the original AAFC Albers equal-area CRS. `grid.json` records its complete extent.
Each full grid cell is 62,500 m² (6.25 ha), not a parcel or a final project footprint.

`ontario_mask.tif` bands are: 1 province touched, 2 centre inside, 3 boundary edge.
Touched-cell rasterization may include edge-only contacts. Mixed boundary cells
need the source boundary for exact geometry and cannot count as full land cells.
Boundary-edge ties use1e-8pixel numerical shifts and explicit closed-cell corner
contacts; this is numerical precision handling, not a distance setback.

`crop_fractions.tif` bands are: 1 source extent, 2 known cover, 3 unknown cover,
4 water (20), 5 occupied cover (34 urban/developed; 35 greenhouse), 6 wetland or
peatland (80/85). Values are fractions of the FULL grid cell, not only its Ontario
portion. The averaging is of native binary indicators, never the class numbers.
Zero, cloud (10), unlisted codes and space outside the source are unknown.
Outside Ontario's touched-cell envelope, fractions are NaN.

`crop_flags.tif` bands are any-presence water, occupied, wetland/peatland, unknown.
Values are 0/1; 255 is outside the Ontario touched-cell envelope. Any positive
source fraction preserves minority classes, including a single original pixel.
A flag says SOME mapped source cover is present: it does not mean 100% of the
250 m cell is water or occupied, and is not a legal exclusion or verified footprint.
Wetland/peatland is a conditional review trigger only, never a default exclusion.

The retained 2025 AAFC Ontario source does NOT cover all northern Ontario. Every
province cell outside its footprint remains unknown; no missing data is cleared.
Source classification can be inaccurate and needs verification before site use.
Even 100% known cover does not resolve other required siting-matrix evidence.

`preparation.json` records source/output hashes, metadata, class lookup, coverage
counts and limitations. The raw source rasters and adopted boundary are unchanged.
"""
    (output / "README.md").write_text(readme, encoding="utf-8")
    files = {name: file_record(output / name) for name in ["grid.json", "ontario_boundary.gpkg", "ontario_mask.tif",
                                                            "crop_fractions.tif", "crop_flags.tif", "README.md"]}
    if any(sha256(path) != expected for path, expected in inputs):
        raise ValueError("Admitted source changed during preparation; outputs cannot be certified")
    manifest = {"schema_version": 1, "created_utc": utc_now(), "status": "prepared_evidence_not_siting_verdict",
                "generator": relative(Path(__file__)), "generator_sha256": sha256(Path(__file__)),
                "source_raster": {**raster_record, "native_metadata": native_metadata},
                "source_boundary": boundary_record, "source_lookup": raster_record["class_lookup"], "source_files_unchanged": True,
                "grid": grid_json, "class_groups": CLASS_GROUPS, "known_class_labels": labels,
                "boundary_geometry_repairs": repairs,
                "boundary_repair_audit": {"invalid_features_before": repairs, "invalid_features_after": int((~frame.is_valid).sum()),
                                          "projected_area_m2_before": before_area, "projected_area_m2_after": float(frame.geometry.area.sum()),
                                          "area_change_m2": float(frame.geometry.area.sum()) - before_area,
                                          "method": "shapely.make_valid only on prepared projected copy; raw boundary untouched"},
                "boundary_mask_statistics": mask_stats,
                "crop_statistics": crop_stats, "files": files,
                "limitations": ["Province-wide grid is not province-wide crop coverage: northern crop evidence is unknown.",
                                "250 m mixed cells are not exact physical footprints; inspect class fractions and boundary-edge mask.",
                                "Presence flags preserve minority evidence but cannot declare the whole cell unavailable.",
                                "Wetland and peatland classes are review evidence only; no blanket avoidance enabled.",
                                "Full classification coverage is not a siting pass: other required evidence remains separate."]}
    write_json(manifest_path, manifest)
    print("Prepared provincial evidence:", relative(manifest_path), flush=True)


if __name__ == "__main__":
    main()
