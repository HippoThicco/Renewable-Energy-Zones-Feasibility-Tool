"""Retain official national cover and extend public Ontario mapped-cover evidence.

Raw NRCan pixels are saved as an unchanged native-resolution Ontario window.
Prepared outputs are separate from the first siting run. AAFC classification
has priority wherever any valid AAFC cover exists in a250m cell. NRCan fills
fully missing AAFC cells; mixed AAFC unknown slivers remain explicit unknowns.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys
import time

import numpy as np
import rasterio
from rasterio.warp import transform_bounds, reproject, Resampling
from rasterio.windows import Window, from_bounds
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, owned, read_json, relative, sha256, utc_now, write_json
from download_rasters import download
from provincial_grid import native_window, profile, read_class_lookup, class_known_table

RAW = ROOT / "data/screening/raw/2026-11-25/additional_landcover"
PREPARED = ROOT / "data/screening/prepared/ontario_siting"
MANIFEST = ROOT / "data/screening/manifests/additional_landcover.json"
COG = "https://datacube-prod-data-public.s3.ca-central-1.amazonaws.com/store/land/landcover/landcover-2020-classification.tif"
GUIDE = "https://datacube-prod-data-public.s3.ca-central-1.amazonaws.com/store/land/landcover/ClassIndex_v2.pdf"
CATALOGUE = "https://open.canada.ca/data/en/dataset/ee1580ab-a23d-4f86-a09b-79763677eb47"
API = "https://open.canada.ca/data/api/action/package_show?id=ee1580ab-a23d-4f86-a09b-79763677eb47"
LABELS = {1: "Temperate or sub-polar needleleaf forest", 2: "Sub-polar taiga needleleaf forest",
          5: "Temperate or sub-polar broadleaf deciduous forest", 6: "Mixed forest",
          8: "Temperate or sub-polar shrubland", 10: "Temperate or sub-polar grassland",
          11: "Sub-polar or polar shrubland-lichen-moss", 12: "Sub-polar or polar grassland-lichen-moss",
          13: "Sub-polar or polar barren-lichen-moss", 14: "Wetland", 15: "Cropland",
          16: "Barren land", 17: "Urban and built-up", 18: "Water", 19: "Snow and ice"}
FRACTIONS = ["source_extent_fraction", "known_class_fraction", "unknown_class_fraction", "water_fraction",
             "occupied_fraction", "wetland_peatland_fraction", "forest_fraction", "shrub_fraction",
             "agricultural_fraction", "urban_fraction", "greenhouse_fraction"]
SUPPORT = ["aafc_known_support_fraction", "nrcan_known_support_fraction"]
FLAGS = ["water_any", "occupied_any", "wetland_peatland_any", "forest_any", "shrub_any",
         "agricultural_any", "urban_any", "greenhouse_any", "unknown_any", "source_priority"]
NRCAN_GROUPS = [[18], [17], [14], [1, 2, 5, 6], [8, 11], [15], [17], []]
AAFC_GROUPS = [[20], [34, 35], [80, 85], [200, 210, 220, 230], [50], list(range(120, 200)), [34], [35]]


def record(path):
    return {"path": relative(path), "sha256": sha256(path), "bytes": path.stat().st_size}


def extract_native():
    destination = RAW / "nrcan-2020-ontario-native.tif"
    receipt = RAW / "nrcan-2020-ontario-native.extract.json"
    grid = read_json(PREPARED / "grid.json")
    grid_hash = sha256(PREPARED / "grid.json")
    if receipt.exists() and destination.exists():
        saved = read_json(receipt)
        if saved["sha256"] != sha256(destination) or saved["grid_sha256"] != grid_hash or saved["source_url"] != COG:
            raise ValueError("Retained native window or requested grid differs from its receipt")
        return destination, saved
    if destination.exists():
        raise ValueError("Untracked native land-cover file; preserve and inspect before continuing")
    RAW.mkdir(parents=True, exist_ok=True)
    header = requests.head(COG, timeout=(30, 60))
    header.raise_for_status()
    partial = destination.with_suffix(".partial.tif")
    started = time.monotonic()
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS="tif",
                      GDAL_HTTP_TIMEOUT="180", GDAL_HTTP_MAX_RETRY="4", GDAL_CACHEMAX=128 * 1024 * 1024):
        with rasterio.open(COG) as source:
            requested = transform_bounds(grid["crs_wkt"], source.crs, *grid["bounds"], densify_pts=101)
            fractional = from_bounds(*requested, transform=source.transform)
            c0, r0 = math.floor(fractional.col_off) - 2, math.floor(fractional.row_off) - 2
            c1 = math.ceil(fractional.col_off + fractional.width) + 2
            r1 = math.ceil(fractional.row_off + fractional.height) + 2
            window = Window(c0, r0, c1 - c0, r1 - r0).intersection(Window(0, 0, source.width, source.height))
            width, height = int(window.width), int(window.height)
            transform = source.window_transform(window)
            source_metadata = {"crs": source.crs.to_string(), "crs_wkt": source.crs.to_wkt(), "resolution_m": list(source.res),
                               "width": source.width, "height": source.height, "nodata": source.nodata, "dtype": source.dtypes[0],
                               "bounds": list(source.bounds), "tags": source.tags(), "block_shapes": [list(v) for v in source.block_shapes]}
            output_profile = {"driver": "GTiff", "width": width, "height": height, "count": 1, "dtype": source.dtypes[0],
                              "crs": source.crs, "transform": transform, "nodata": source.nodata, "tiled": True,
                              "blockxsize": 512, "blockysize": 512, "compress": "DEFLATE", "zlevel": 6, "BIGTIFF": "IF_SAFER"}
            print(f"Extracting native Ontario window {width} × {height} at30m; national download avoided", flush=True)
            counts = np.zeros(256, dtype="uint64")
            with rasterio.open(partial, "w", **output_profile) as target:
                for row in range(0, height, 1024):
                    size = min(1024, height - row)
                    native = source.read(1, window=Window(window.col_off, window.row_off + row, width, size))
                    target.write(native, 1, window=Window(0, row, width, size))
                    counts += np.bincount(native.ravel(), minlength=256).astype("uint64")
                    print(f"Native source rows {row + size}/{height}; elapsed {time.monotonic() - started:.1f}s", flush=True)
                target.set_band_description(1, "Original NRCan2020 categorical class")
                target.update_tags(source_url=COG, source_window=str(list(window.flatten())),
                                   processing="Lossless native source-grid window. No class resampling or styling.")
    partial.replace(destination)
    result = {**record(destination), "source_url": COG, "retrieved_utc": utc_now(), "grid_sha256": grid_hash,
              "source_metadata": source_metadata, "requested_grid_bounds": grid["bounds"], "requested_grid_crs": grid["crs"],
              "native_window": list(window.flatten()), "crs": source_metadata["crs"], "transform": list(transform)[:6],
              "width": width, "height": height, "resolution_m": [30, 30], "nodata": 0,
              "native_class_counts_bbox": {str(i): int(v) for i, v in enumerate(counts) if v},
              "remote_etag": header.headers.get("ETag"), "remote_last_modified": header.headers.get("Last-Modified"),
              "remote_content_length": int(header.headers.get("Content-Length", 0)),
              "scope": "Native30m rectangle covering the complete adopted Ontario analysis envelope plus two source pixels; includes outside-province context",
              "processing": "HTTP byte-range reads; original numeric cells retained; lossless GeoTIFF re-encoding only",
              "elapsed_seconds": round(time.monotonic() - started, 2)}
    write_json(receipt, result)
    return destination, result


def summarize(source, transform, shape, crs, known_table, groups):
    fractions = np.zeros((len(FRACTIONS), *shape), dtype="float32")
    fractions[2] = 1
    data = native_window(source, transform, shape, crs)
    if data is None:
        return fractions
    values, extent, native_transform = data
    known = known_table[values]
    known[extent == 0] = 0
    for band in range(len(FRACTIONS)):
        if band == 0:
            indicator = extent
        elif band == 1:
            indicator = known
        elif band == 2:
            indicator = 1 - known
        elif not groups[band - 3]:
            continue
        else:
            indicator = np.isin(values, groups[band - 3]).astype("uint8")
            indicator[(extent == 0) | (known == 0)] = 0
        reproject(indicator, fractions[band], src_transform=native_transform, src_crs=source.crs,
                  dst_transform=transform, dst_crs=crs, src_nodata=None, dst_nodata=None,
                  resampling=Resampling.average, num_threads=1, warp_mem_limit=64, init_dest_nodata=False)
    np.clip(fractions, 0, 1, out=fractions)
    if not np.allclose(fractions[1] + fractions[2], 1, atol=2e-6):
        raise ValueError("Known and unknown native-class fractions must exhaust the full target cell")
    return fractions


def combine(aafc, nrcan):
    """Preserve primary fractions; fill only completely missing primary cells."""
    primary = aafc[1] > 0
    selected = np.where(primary[None, :, :], aafc, nrcan)
    support = np.stack([np.where(primary, aafc[1], 0), np.where(primary, 0, nrcan[1])])
    merged = np.concatenate([selected, support], axis=0)
    flags = np.stack([selected[i] > 0 for i in range(3, 11)] + [selected[2] > 0]).astype("uint8")
    priority = np.where(selected[1] == 0, 0, np.where(primary, 1, 2)).astype("uint8")
    return merged, np.concatenate([flags, priority[None, :, :]], axis=0)


def prepare(native, source_record, references):
    grid = read_json(PREPARED / "grid.json")
    prep_manifest = read_json(PREPARED / "preparation.json")
    aafc_record = prep_manifest["source_raster"]
    aafc = owned(aafc_record["raster"])
    if sha256(aafc) != aafc_record["sha256"]:
        raise ValueError("Original AAFC classification changed")
    labels = read_class_lookup(owned(aafc_record["class_lookup"]["file"]))
    aafc_known = class_known_table(labels)
    nrcan_known = np.zeros(256, dtype="uint8")
    nrcan_known[list(LABELS)] = 1
    paths = {"nrcan_fractions": PREPARED / "landcover_extension_nrcan_fractions.tif",
             "merged_fractions": PREPARED / "landcover_extension_merged_fractions.tif",
             "merged_flags": PREPARED / "landcover_extension_merged_flags.tif"}
    temporary = {k: v.with_suffix(".part.tif") for k, v in paths.items()}
    stats = {"ontario_cells": 0, "aafc_primary_cells": 0, "nrcan_fill_cells": 0, "neither_known_cells": 0,
             "aafc_unknown_any_cells": 0, "merged_unknown_any_cells": 0,
             "aafc_known_cell_equivalents": 0.0, "merged_known_cell_equivalents": 0.0}
    flag_counts = np.zeros(len(FLAGS) - 1, dtype="int64")
    started = time.monotonic()
    with rasterio.Env(GDAL_CACHEMAX=128 * 1024 * 1024), rasterio.open(PREPARED / "ontario_mask.tif") as domain, \
            rasterio.open(native) as nsrc, rasterio.open(aafc) as asrc, \
            rasterio.open(PREPARED / "crop_fractions.tif") as original, \
            rasterio.open(temporary["nrcan_fractions"], "w", **profile({**grid, "transform": domain.transform}, domain.crs, len(FRACTIONS), "float32", float("nan"))) as nf, \
            rasterio.open(temporary["merged_fractions"], "w", **profile({**grid, "transform": domain.transform}, domain.crs, len(FRACTIONS) + len(SUPPORT), "float32", float("nan"))) as mf, \
            rasterio.open(temporary["merged_flags"], "w", **profile({**grid, "transform": domain.transform}, domain.crs, len(FLAGS), "uint8", 255)) as flag:
        for ds, names in [(nf, FRACTIONS), (mf, FRACTIONS + SUPPORT), (flag, FLAGS)]:
            for band, name in enumerate(names, 1):
                ds.set_band_description(band, name)
        for number, (_, window) in enumerate(domain.block_windows(1), 1):
            inside = domain.read(1, window=window).astype(bool)
            shape = inside.shape
            if inside.any():
                transform = domain.window_transform(window)
                n = summarize(nsrc, transform, shape, domain.crs, nrcan_known, NRCAN_GROUPS)
                a = summarize(asrc, transform, shape, domain.crs, aafc_known, AAFC_GROUPS)
                previous = original.read(window=window)
                if not np.allclose(a[:6, inside], previous[:, inside], atol=1e-7):
                    raise ValueError("New AAFC evidence differs from retained original preparation")
                merged, flags = combine(a, n)
                stats["ontario_cells"] += int(inside.sum())
                for value, key in [(1, "aafc_primary_cells"), (2, "nrcan_fill_cells"), (0, "neither_known_cells")]:
                    stats[key] += int(np.count_nonzero((flags[-1] == value) & inside))
                stats["aafc_unknown_any_cells"] += int(np.count_nonzero((a[2] > 0) & inside))
                stats["merged_unknown_any_cells"] += int(np.count_nonzero((merged[2] > 0) & inside))
                stats["aafc_known_cell_equivalents"] += float(a[1, inside].sum(dtype="float64"))
                stats["merged_known_cell_equivalents"] += float(merged[1, inside].sum(dtype="float64"))
                flag_counts += flags[:-1, inside].sum(axis=1, dtype="int64")
                n[:, ~inside], merged[:, ~inside], flags[:, ~inside] = np.nan, np.nan, 255
            else:
                n = np.full((len(FRACTIONS), *shape), np.nan, dtype="float32")
                merged = np.full((len(FRACTIONS) + len(SUPPORT), *shape), np.nan, dtype="float32")
                flags = np.full((len(FLAGS), *shape), 255, dtype="uint8")
            nf.write(n, window=window)
            mf.write(merged, window=window)
            flag.write(flags, window=window)
            if number % 50 == 0:
                print(f"Prepared land-cover extension block {number}; elapsed {time.monotonic() - started:.1f}s", flush=True)
        for ds in [nf, mf]:
            ds.update_tags(units="fraction_of_full_250m_cell", aggregation="Average of native binary indicators; never average of categorical class codes",
                           scope="Mapped cover only; no legal clearance, scoring, ranking, parcel or engineering determination")
        flag.update_tags(unknown="Zero/cloud/unlisted or absent source remains unknown", source_priority="0 neither known;1 AAFC2025 primary;2 NRCan2020 gap fill;255 outside domain")
    for key, path in paths.items():
        temporary[key].replace(path)
    stats["merged_flag_cell_counts"] = dict(zip(FLAGS[:-1], flag_counts.tolist()))
    stats["native_cover_known_fraction_before"] = stats["aafc_known_cell_equivalents"] / stats["ontario_cells"]
    stats["native_cover_known_fraction_after"] = stats["merged_known_cell_equivalents"] / stats["ontario_cells"]
    stats["runtime_seconds"] = round(time.monotonic() - started, 2)
    readme = PREPARED / "landcover_extension_README.md"
    readme.write_text("""# Public land-cover extension

This separate preparation extends mapped cover across Ontario using NRCan's
2020 national30m classification. The original AAFC2025 raster and the first
provincial preparation remain unchanged. The raw NRCan file is an unchanged
native-resolution source window, not a styled map image or a250m resample.

## Source priority

AAFC2025 retains priority wherever a250m cell contains any valid AAFC class.
NRCan2020 fills cells with zero known AAFC cover. A partially unknown AAFC cell
keeps its original unknown fraction; no assumption is made about spatial overlap
between two differently projected native grids. Source priority is explicit.

## Prepared files

- `landcover_extension_nrcan_fractions.tif`: all NRCan evidence, independent of AAFC.
- `landcover_extension_merged_fractions.tif`: selected evidence and source-support fractions.
- `landcover_extension_merged_flags.tif`: minority-preserving any-presence flags plus source priority.
- `landcover_extension.json`: full metadata, sources, class mappings and hashes.

Fraction bands1–11 are source extent, known, unknown, water, occupied cover,
wetland/peatland, forest, shrub, agriculture, urban and greenhouse. Merged bands
12–13 are the AAFC and NRCan known-support fractions. Fractions describe the full
250m cell, including mixed boundary cells, and use native binary-indicator area
averaging. Class numbers are never averaged. Outside Ontario is NaN.

Flag bands1–9 are any water, occupied, wetland/peatland, forest, shrub, agriculture,
urban, greenhouse and unknown. Band10 is source priority:0 neither source known,
1 AAFC2025,2 NRCan2020,255 outside Ontario. Other flag bands are0/1 with255 outside.

AAFCurban34 is distinguished from greenhouse35. NRCanurban17 groups urban and
built-up cover; it cannot identify separate highways, road widths, right-of-way,
or individual buildings. Neither forest, agriculture nor wetland class establishes
a current legal designation, regulatory significance, permission or exclusion.

The catalogue, publisher class guide and native source-window extraction receipts
are retained under `data/screening/raw/2026-11-25/additional_landcover/`.
Mapped cover can be dated or misclassified. This closes a numerical evidence gap;
it does not clear legal, planning, receptor, tenure, aviation or engineering checks.
""", encoding="utf-8")
    result = {"schema_version": 1, "created_utc": utc_now(), "status": "prepared_public_cover_extension",
              "source_id": "nrcan_landcover_2020", "title": "NRCan2020 Land Cover of Canada; native Ontario extraction",
              "source_url": COG, "source_reference": CATALOGUE, "license": "Open Government Licence - Canada",
              "license_url": "https://open.canada.ca/en/open-government-licence-canada", "publisher": "Natural Resources Canada",
              "vintage": "2020 reference cover; publisher catalogue modified2025-09-23; source file last modified2024-03-12",
              "retrieved_utc": source_record["retrieved_utc"], "source_raster": source_record, "references": references,
              "class_labels": LABELS, "class_groups": {"nrcan": dict(zip(FRACTIONS[3:], NRCAN_GROUPS)), "aafc": dict(zip(FRACTIONS[3:], AAFC_GROUPS))},
              "grid_sha256": sha256(PREPARED / "grid.json"), "domain_sha256": sha256(PREPARED / "ontario_mask.tif"),
              "aafc_source": {"path": aafc_record["raster"], "sha256": aafc_record["sha256"], "vintage": "2025"},
              "priority_rule": "Use AAFC2025 wherever any valid AAFC classification exists in the full250m cell. Fill cells with zero AAFCknown fraction from NRCan2020. Mixed primary unknown portions remain unresolved; no assumed subcell overlap or weighted mixing.",
              "fractions": {name: i + 1 for i, name in enumerate(FRACTIONS + SUPPORT)},
              "flags": {name: i + 1 for i, name in enumerate(FLAGS)}, "statistics": stats,
              "files": {**{key: record(path) for key, path in paths.items()}, "readme": record(readme)}, "generator": record(Path(__file__)),
              "limitations": ["Mapped-cover evidence is not legal/planning clearance, consent, tenure, classified receptors or engineering feasibility.",
                              "NRCan gap-fill is circa2020; AAFC is2025. Neither establishes current field conditions.",
                              "Native30m pixels are coarsened to250m indicator fractions with minority flags retained. Cells are not parcels or individual footprints.",
                              "Urban/built-up class has no separate highway/road category; no road footprint or right-of-way is inferred.",
                              "Forest, shrub, agriculture and wetland classes are review/context indicators, not legal designations or default exclusions.",
                              "AAFCurban34 and greenhouse35 are separately exposed; NRCanurban17 cannot distinguish greenhouses.",
                              "Fractions describe the full grid cell, including mixed boundary cells; use the unchanged Ontario boundary-edge mask."]}
    write_json(MANIFEST, result)
    write_json(PREPARED / "landcover_extension.json", result)
    print("Land-cover coverage:", stats, flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquire-only", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    if args.prepare_only:
        native = RAW / "nrcan-2020-ontario-native.tif"
        extraction = read_json(RAW / "nrcan-2020-ontario-native.extract.json")
        if sha256(native) != extraction["sha256"]:
            raise ValueError("Retained native extraction changed")
    else:
        download(GUIDE, RAW / "nrcan-2020-class-index.pdf")
        download(API, RAW / "nrcan-2020-catalogue.json")
        native, extraction = extract_native()
    references = {name: read_json(RAW / (name + ".download.json")) for name in ["nrcan-2020-class-index.pdf", "nrcan-2020-catalogue.json"]}
    for reference in references.values():
        if sha256(owned(reference["file"])) != reference["sha256"]:
            raise ValueError("Retained publisher metadata or classification guide changed")
    if not args.acquire_only:
        prepare(native, extraction, references)


if __name__ == "__main__":
    main()
