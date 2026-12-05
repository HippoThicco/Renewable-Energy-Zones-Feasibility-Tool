"""Derive a non-destructive Southwestern Ontario Wind sensitivity screening run
removing the blanket 550 m all-buildings setback while preserving physical 0 m building
footprints and all environmental, road, rail, airport, CLI soil, and WCO rules.

Reads strictly from outputs/screening/2026-11-29-sw-ontario-osm-01 and never
modifies historical runs or protected main-map baselines.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import shutil
import sys
import time

import numpy as np
import rasterio

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".clustering_dependencies"))
sys.path.insert(0, str(ROOT / "tools/screening"))

from scipy.ndimage import label as nd_label  # noqa: E402
from common import check_map_unchanged, read_json, relative, sha256, utc_now, write_json  # noqa: E402


def derive_scenario(source_dir: Path, output_dir: Path, min_wind_ha: float = 25.0) -> dict:
    t_start = time.time()
    source_dir = source_dir.resolve()
    output_dir = output_dir.resolve()
    if not (source_dir / "run.json").is_file():
        raise FileNotFoundError(f"Missing baseline screening run: {source_dir}")
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing scenario directory: {output_dir}")

    before_map = check_map_unchanged()

    base_study_cfg = read_json(source_dir / "Study Config.json")
    base_catalog = read_json(source_dir / "Reason Catalog.json")
    base_evidence = read_json(source_dir / "Evidence Inventory.json")
    base_run = read_json(source_dir / "run.json")

    with rasterio.open(source_dir / "wind_status.tif") as ds_ws:
        wind_status = ds_ws.read(1)
        crs = ds_ws.crs
        transform = ds_ws.transform
    with rasterio.open(source_dir / "wind_exclusions.tif") as ds_we:
        wind_ex = ds_we.read(1)
    with rasterio.open(source_dir / "wind_reviews.tif") as ds_wr:
        wind_rev = ds_wr.read(1)
    with rasterio.open(source_dir / "building_footprint_mask.tif") as ds_bm:
        bldg0 = ds_bm.read(1) > 0

    catalog = copy.deepcopy(base_catalog)
    max_ex_bit = max(int(v["bit"]) for v in catalog.values() if v.get("channel") == "exclusion")
    max_rev_bit = max(int(v["bit"]) for v in catalog.values() if v.get("channel") == "review")

    ex0_bit = max_ex_bit + 1
    rev550_bit = max_rev_bit + 1

    catalog["building_footprint_0m"] = {
        "bit": ex0_bit,
        "bitmask": str(1 << ex0_bit),
        "channel": "exclusion",
        "state": "excluded",
        "label": "Mapped ODB/LIO/OSM physical building footprint (0 m; 550 m setback removed)",
        "technologies": ["wind"],
    }
    catalog["wind_receptor_550m_review"] = {
        "bit": rev550_bit,
        "bitmask": str(1 << rev550_bit),
        "channel": "review",
        "state": "conditional",
        "label": "Within 550 m of a mapped building — verify O. Reg. 359/09 non-participating noise receptor at site level",
        "technologies": ["wind"],
    }
    if "building_setback_wind_550m" in catalog:
        catalog["building_setback_wind_550m"]["technologies"] = []

    land = wind_status > 0
    land_px = int(np.count_nonzero(land))
    b_bldg550 = np.uint64(1 << int(catalog["building_setback_wind_550m"]["bit"]))
    b_bldg0 = np.uint64(1 << ex0_bit)
    r_550 = np.uint64(1 << rev550_bit)
    r_sliver = np.uint64(1 << int(catalog["below_minimum_patch_area"]["bit"]))

    was_550 = (wind_ex & b_bldg550) != 0
    new_wind_ex = np.where(
        land,
        (wind_ex & (~b_bldg550)) | np.where(bldg0, b_bldg0, np.uint64(0)),
        np.uint64(0),
    )
    open_raw = land & (new_wind_ex == 0)
    raw_open_px = int(np.count_nonzero(open_raw))

    res_m = int(base_study_cfg["sample_m"])
    px_km2 = (res_m ** 2) / 1e6
    min_pixels = int(round((min_wind_ha * 10_000.0) / (res_m ** 2)))

    comp_labels, n_comp = nd_label(open_raw)
    if n_comp > 0 and min_pixels > 1:
        sizes = np.bincount(comp_labels.ravel(), minlength=n_comp + 1)
        keep_ids = np.flatnonzero(sizes >= min_pixels)
        keep_ids = keep_ids[keep_ids > 0]
        retained_mask = np.isin(comp_labels, keep_ids)
    else:
        retained_mask = open_raw
    del comp_labels

    sliver_mask = open_raw & (~retained_mask)
    retained_patches_arr, retained_patches = nd_label(retained_mask)

    new_wind_status = np.zeros_like(wind_status, dtype="uint8")
    new_wind_status[land & (~open_raw)] = 1
    new_wind_status[sliver_mask] = 2
    new_wind_status[retained_mask] = 3

    new_wind_rev = (
        (wind_rev & (~r_sliver))
        | np.where(sliver_mask, r_sliver, np.uint64(0))
        | np.where(land & was_550, r_550, np.uint64(0))
    )

    output_dir.mkdir(parents=True)

    def write_tif(name: str, arr: np.ndarray, nodata: int = 0) -> None:
        with rasterio.open(
            output_dir / name,
            "w",
            driver="GTiff",
            width=arr.shape[1],
            height=arr.shape[0],
            count=1,
            crs=crs,
            transform=transform,
            dtype=arr.dtype,
            nodata=nodata,
            compress="deflate",
            tiled=True,
            blockxsize=256,
            blockysize=256,
        ) as ds:
            ds.write(arr, 1)

    write_tif("wind_status.tif", new_wind_status, nodata=0)
    write_tif("wind_exclusions.tif", new_wind_ex.astype("uint64"), nodata=0)
    write_tif("wind_reviews.tif", new_wind_rev.astype("uint64"), nodata=0)
    write_tif("wind_patches.tif", retained_patches_arr.astype("int32"), nodata=0)

    # Copy unchanged Solar rasters & shared context layers
    for fname in (
        "solar_status.tif",
        "solar_exclusions.tif",
        "solar_reviews.tif",
        "solar_patches.tif",
        "building_footprint_mask.tif",
        "osm_power_context.gpkg",
        "Source Inputs.json",
    ):
        shutil.copy2(source_dir / fname, output_dir / fname)

    # Update Study Config, Evidence Inventory & run.json
    study_cfg = copy.deepcopy(base_study_cfg)
    base_prefix = str(base_study_cfg.get("name") or base_run["run_id"]).split("·")[0].strip()
    study_cfg["study_id"] = f"{base_study_cfg['study_id']}-wind-no550m"
    study_cfg["name"] = f"{base_prefix} · Wind No-550m Building Setback (50 m)"
    study_cfg["osm_rules"]["wind_building_setback_m"] = 0.0
    study_cfg["osm_rules"]["min_patch_wind_ha"] = min_wind_ha
    study_cfg["derived_from_run"] = base_run["run_id"]

    evidence = copy.deepcopy(base_evidence)
    bldg0_px = int(np.count_nonzero(land & bldg0))
    evidence["building_footprint_0m"] = {
        "channel": "exclusion",
        "pixels": bldg0_px,
        "area_km2": round(bldg0_px * px_km2, 4),
        "note": "Combined ODB+LIO+OSM footprints (0 m physical footprint; 550 m setback removed)",
    }
    was550_px = int(np.count_nonzero(land & was_550))
    evidence["wind_receptor_550m_review"] = {
        "channel": "review",
        "pixels": was550_px,
        "area_km2": round(was550_px * px_km2, 4),
        "note": "Land within 550 m of a mapped building; O. Reg. 359/09 non-participating noise receptor check required at site level",
    }

    wind_ex_counts: dict[str, int] = {}
    for key, item in catalog.items():
        if item.get("channel") == "exclusion":
            if "wind" in item.get("technologies", []):
                bit_mask = np.uint64(1 << int(item["bit"]))
                wind_ex_counts[key] = int(np.count_nonzero((new_wind_ex & bit_mask) != 0))
            else:
                wind_ex_counts[key] = 0

    wind_rev_counts: dict[str, int] = {}
    for key, item in catalog.items():
        if item.get("channel") == "review":
            bit_mask = np.uint64(1 << int(item["bit"]))
            wind_rev_counts[key] = int(np.count_nonzero((new_wind_rev & bit_mask) != 0))

    counts = copy.deepcopy(base_run["counts"])
    counts["wind"] = {
        "domain": land_px,
        "excluded": int(np.count_nonzero(new_wind_status == 1)),
        "unresolved": int(np.count_nonzero(new_wind_status == 2)),
        "potential": int(np.count_nonzero(new_wind_status == 3)),
        "raw_potential_before_min_patch_km2": round(raw_open_px * px_km2, 4),
        "sub_threshold_sliver_km2": round(int(np.count_nonzero(sliver_mask)) * px_km2, 4),
        "retained_potential_km2": round(int(np.count_nonzero(new_wind_status == 3)) * px_km2, 4),
        "minimum_contiguous_patch_ha": min_wind_ha,
        "minimum_contiguous_pixels": min_pixels,
        "retained_contiguous_patches": int(retained_patches),
        "exclusion_reasons": wind_ex_counts,
        "review_reasons": wind_rev_counts,
    }

    write_json(output_dir / "Study Config.json", study_cfg)
    write_json(output_dir / "Evidence Inventory.json", evidence)
    write_json(output_dir / "Reason Catalog.json", catalog)

    after_map = check_map_unchanged()
    if before_map != after_map:
        raise RuntimeError("Protected main map files changed unexpectedly")

    files = {p.name: sha256(p) for p in sorted(output_dir.iterdir()) if p.is_file()}
    run_record = {
        "schema_version": 1,
        "run_id": output_dir.name,
        "derived_from_run": base_run["run_id"],
        "created_utc": utc_now(),
        "elapsed_seconds": round(time.time() - t_start, 1),
        "public_sources_only": True,
        "mode": "osm_hybrid_reviewed_screen_no_scores",
        "study_key": f"{base_run.get('study_key', 'study')}_wind_no550m",
        "study_name": study_cfg["name"],
        "study_config": relative(output_dir / "Study Config.json"),
        "osm_rules": study_cfg["osm_rules"],
        "grid": base_run["grid"],
        "counts": counts,
        "files": files,
        "map_protection": after_map,
    }
    write_json(output_dir / "run.json", run_record)

    w = counts["wind"]
    print(
        f"[SW · WIND NO-550M] Raw open: {w['raw_potential_before_min_patch_km2']:,.2f} km² -> "
        f"Filtered slivers (<{min_wind_ha:g} ha): {w['sub_threshold_sliver_km2']:,.2f} km² -> "
        f"Retained viable: {w['retained_potential_km2']:,.2f} km² across {w['retained_contiguous_patches']:,} patches "
        f"in {run_record['elapsed_seconds']}s -> {relative(output_dir)}",
        flush=True,
    )
    return run_record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=ROOT / "outputs" / "screening" / "2026-11-29-sw-ontario-osm-01",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "outputs" / "screening" / "2026-11-29-sw-ontario-osm-02-wind-no550m",
    )
    parser.add_argument("--min-wind-ha", type=float, default=25.0)
    args = parser.parse_args()
    derive_scenario(args.source, args.output, min_wind_ha=args.min_wind_ha)


if __name__ == "__main__":
    main()
