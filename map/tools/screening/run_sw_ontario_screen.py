"""Southwestern Ontario 50 m Hybrid OpenStreetMap + Official REZ Screening Engine.

Score-free screening across 16 upper-/single-tier Southwestern Ontario regions
(105 municipalities, 37,974.1 km² land area) on an exact EPSG:26917 50 m grid.
Uses bounded spatial queries and single uint64 bitmask accumulation so peak RAM
stays low while preserving exact bit-level exclusion and review provenance.
"""
from __future__ import annotations

import argparse
import csv
import gc
import json
from pathlib import Path
import sys
import time
import warnings

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
from pyproj import Transformer
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds
from rasterio.windows import Window
import shapely
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".clustering_dependencies"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scipy.ndimage import distance_transform_edt, label as nd_label  # noqa: E402
from common import (  # noqa: E402
    DATA,
    check_map_unchanged,
    owned,
    read_json,
    relative,
    sha256,
    utc_now,
    write_json,
)
from regional_vector_masks import odb_sources, source_query_pages, source_record  # noqa: E402
from run_osm_reviewed_pilot import EXCLUSION_CATALOG, REVIEW_CATALOG, clean_geoms  # noqa: E402
from run_reviewed_pilot import soil_predicates  # noqa: E402

CRS = "EPSG:26917"
RESOLUTION = 50
BOUNDS = (320000.0, 4615000.0, 630000.0, 5025000.0)
WIDTH = int(round((BOUNDS[2] - BOUNDS[0]) / RESOLUTION))   # 6200
HEIGHT = int(round((BOUNDS[3] - BOUNDS[1]) / RESOLUTION))  # 8200
SHAPE = (HEIGHT, WIDTH)
TRANSFORM = from_origin(BOUNDS[0], BOUNDS[3], RESOLUTION, RESOLUTION)
DOMAIN_BOX = box(*BOUNDS)
HALO_BOX = box(BOUNDS[0] - 2000.0, BOUNDS[1] - 2000.0, BOUNDS[2] + 2000.0, BOUNDS[3] + 2000.0)

GGH_COVERED_REGIONS = frozenset({
    "COUNTY OF WELLINGTON",
    "CITY OF GUELPH",
    "COUNTY OF DUFFERIN",
    "REGIONAL MUNICIPALITY OF WATERLOO",
    "COUNTY OF BRANT",
    "CITY OF BRANTFORD",
    "HALDIMAND COUNTY",
})


def burn_geoms(
    geoms,
    out: np.ndarray | None = None,
    *,
    buffer_m: float = 0.0,
    all_touched: bool = True,
    chunk_size: int = 25000,
    quad_segs: int = 4,
) -> np.ndarray:
    """Rasterize geometries cleanly onto a bool mask in bounded chunks."""
    target = np.zeros(SHAPE, dtype=bool) if out is None else out
    arr = np.asarray(geoms, dtype=object)
    n = len(arr)
    if n == 0:
        return target
    for start in range(0, n, chunk_size):
        sub = arr[start : start + chunk_size]
        sub = np.asarray([g for g in sub if g is not None and not g.is_empty], dtype=object)
        if len(sub) == 0:
            continue
        if buffer_m > 0:
            sub = shapely.buffer(sub, buffer_m, quad_segs=quad_segs)
        rasterize(
            ((g, 1) for g in sub if g is not None and not g.is_empty),
            out=target.view("uint8"),
            transform=TRANSFORM,
            merge_alg=rasterio.enums.MergeAlg.replace,
            all_touched=all_touched,
        )
    return target


def burn_buffered_direct(
    geoms,
    buffer_m: float,
    *,
    all_touched: bool = False,
    chunk_size: int = 20000,
) -> np.ndarray:
    """Rasterize buffered geometries chunk-by-chunk without losing existing True cells."""
    target = np.zeros(SHAPE, dtype=bool)
    arr = np.asarray(geoms, dtype=object)
    n = len(arr)
    for start in range(0, n, chunk_size):
        sub = arr[start : start + chunk_size]
        sub = np.asarray([g for g in sub if g is not None and not g.is_empty], dtype=object)
        if len(sub) == 0:
            continue
        if buffer_m > 0:
            sub = shapely.buffer(sub, buffer_m, quad_segs=4)
        chunk_rast = rasterize(
            ((g, 1) for g in sub if g is not None and not g.is_empty),
            out_shape=SHAPE,
            transform=TRANSFORM,
            all_touched=all_touched,
            dtype="uint8",
        )
        target |= chunk_rast.astype(bool)
    return target


def concat_geoms(*frames: gpd.GeoDataFrame) -> np.ndarray:
    parts = [np.asarray(f.geometry.array, dtype=object) for f in frames if len(f)]
    if not parts:
        return np.empty(0, dtype=object)
    return np.concatenate(parts)


def _reproject_array(geoms, src_crs, dst_crs: str = CRS):
    g2d = shapely.force_2d(np.asarray(geoms, dtype=object))
    if str(src_crs) == dst_crs:
        return g2d
    tr = Transformer.from_crs(src_crs, dst_crs, always_xy=True)
    return shapely.transform(g2d, lambda c: np.column_stack(tr.transform(c[:, 0], c[:, 1])))


def stream_gdb_to_mask(source_spec: dict, halo_geom=HALO_BOX, *, buffer_m: float = 0.0, all_touched: bool = True) -> tuple[np.ndarray, int]:
    """Stream large native OpenFileGDB layers directly onto a 50 m boolean mask."""
    q_bbox = transform_bounds(CRS, source_spec["crs"], *halo_geom.bounds, densify_pts=31)
    mask = np.zeros(SHAPE, dtype=bool)
    count = 0

    for page in source_query_pages(source_spec, q_bbox, page_size=50000):
        count += len(page)
        geoms = _reproject_array(page.geometry.array, source_spec["crs"], CRS)
        valid = np.asarray([g is not None and not g.is_empty for g in geoms], dtype=bool)
        if not valid.any():
            continue
        sub = geoms[valid]
        for start in range(0, len(sub), 20000):
            part = sub[start : start + 20000]
            if buffer_m > 0:
                part = shapely.buffer(part, buffer_m, quad_segs=4)
            rast = rasterize(
                ((g, 1) for g in part if g is not None and not g.is_empty),
                out_shape=SHAPE,
                transform=TRANSFORM,
                all_touched=all_touched,
                dtype="uint8",
            )
            mask |= rast.astype(bool)
        del page, geoms, sub
    return mask, count


def sample_aafc_strips(crop_path: Path, land_mask: np.ndarray, valid_codes: set[int]) -> dict[str, np.ndarray]:
    """Sample AAFC 2025 30 m crop cover onto the 50 m SW Ontario grid in 256-row strips."""
    out = {
        "aafc_developed": np.zeros(SHAPE, dtype=bool),
        "forest_woodland": np.zeros(SHAPE, dtype=bool),
        "water": np.zeros(SHAPE, dtype=bool),
        "wetlands": np.zeros(SHAPE, dtype=bool),
        "landcover_missing": np.zeros(SHAPE, dtype=bool),
        "open_cover": np.zeros(SHAPE, dtype=bool),
    }
    valid_arr = np.asarray(sorted(valid_codes - {0, 10}), dtype="int32")

    with rasterio.open(crop_path) as ds:
        tr = Transformer.from_crs(CRS, ds.crs, always_xy=True)
        inv = ~ds.transform
        x_vec = BOUNDS[0] + (np.arange(WIDTH) + 0.5) * RESOLUTION

        for r0 in range(0, HEIGHT, 256):
            r1 = min(HEIGHT, r0 + 256)
            land_strip = land_mask[r0:r1]
            if not land_strip.any():
                continue
            y_vec = BOUNDS[3] - (np.arange(r0, r1) + 0.5) * RESOLUTION
            xx, yy = np.meshgrid(x_vec, y_vec)
            sx, sy = tr.transform(xx[land_strip], yy[land_strip])
            sc = np.floor(inv.a * sx + inv.b * sy + inv.c).astype("int64")
            sr = np.floor(inv.d * sx + inv.e * sy + inv.f).astype("int64")
            inside = (sr >= 0) & (sc >= 0) & (sr < ds.height) & (sc < ds.width)
            if not inside.all():
                raise ValueError("AAFC 2025 raster does not cover all Southwestern Ontario land pixels")
            win = Window(int(sc.min()), int(sr.min()), int(sc.max() - sc.min() + 1), int(sr.max() - sr.min() + 1))
            native = ds.read(1, window=win, masked=False)
            vals = native[sr - int(sr.min()), sc - int(sc.min())]

            # Scatter categorical masks back into strip slice
            rr_idx, cc_idx = np.nonzero(land_strip)
            rr_abs = r0 + rr_idx
            out["aafc_developed"][rr_abs, cc_idx] = np.isin(vals, [34, 35])
            out["forest_woodland"][rr_abs, cc_idx] = np.isin(vals, [200, 210, 220, 230])
            out["water"][rr_abs, cc_idx] = vals == 20
            out["wetlands"][rr_abs, cc_idx] = np.isin(vals, [80, 85])
            out["landcover_missing"][rr_abs, cc_idx] = ~np.isin(vals, valid_arr)
            out["open_cover"][rr_abs, cc_idx] = np.isin(vals, [30, 50, 60, 110])

    return out


def run_screen(
    output_dir: Path,
    min_solar_ha: float = 5.0,
    min_wind_ha: float = 25.0,
    solar_bldg_buffer_m: float = 50.0,
    wind_bldg_buffer_m: float = 550.0,
    highway_rail_buffer_m: float = 50.0,
    local_road_buffer_m: float = 20.0,
) -> dict:
    t_start = time.time()
    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing screening directory: {output_dir}")
    output_dir.mkdir(parents=True)

    before_map = check_map_unchanged()
    inputs_log: dict = {}

    def admit(p: str | Path, expected: str | None = None, role: str = "") -> Path:
        full = owned(p)
        rel = relative(full)
        if rel not in inputs_log:
            digest = sha256(full)
            if expected and digest != expected:
                raise ValueError(f"SHA-256 mismatch on {rel}")
            inputs_log[rel] = {"sha256": digest, "bytes": full.stat().st_size, "role": role}
        return full

    sw_manifest_path = admit("data/screening/manifests/sw_ontario_2026-11-29.json", role="SW Ontario acquisition manifest")
    sw_manifest = read_json(sw_manifest_path)
    provincial = read_json(admit("data/screening/manifests/provincial_sources.json", role="Provincial sources"))["layers"]
    additional = read_json(admit("data/screening/manifests/additional_sources.json", role="Additional native archives"))["layers"]
    rasters = read_json(admit("data/screening/manifests/rasters.json", role="Raster sources"))["layers"]

    # Admit SW-specific prepared & raw packages
    local_prep = sw_manifest["local_preparations"]
    ext_acq = sw_manifest["external_acquisitions"]
    bnd_path = admit(local_prep["boundary"]["path"], local_prep["boundary"]["sha256"], "SW Ontario boundary (105 munis)")
    osm_gpkg = admit(ext_acq["osm_sw_ontario"]["path"], ext_acq["osm_sw_ontario"]["gpkg_sha256"], "OSM SW Ontario extract")
    ggh_path = admit(local_prep["ggh_agricultural_land_base"]["path"], local_prep["ggh_agricultural_land_base"]["sha256"], "GGH agricultural land base (SW)")
    orn_maj_path = admit(local_prep["orn_major_highways"]["path"], local_prep["orn_major_highways"]["sha256"], "ORN major highways (SW)")
    canvec_path = admit(local_prep["canvec_stations"]["path"], local_prep["canvec_stations"]["sha256"], "CanVec stations (SW)")
    soil_path = admit(ext_acq["soil_cli"]["path"], ext_acq["soil_cli"]["gpkg_sha256"], "OMAFA CLI soil capability (SW)")
    nhs_path = admit(ext_acq["natural_heritage"]["path"], ext_acq["natural_heritage"]["gpkg_sha256"], "LIO Natural Heritage System (SW)")
    mrdem_slope_path = admit(ext_acq["mrdem_slope"]["slope_path"], ext_acq["mrdem_slope"]["slope_sha256"], "NRCan MRDEM 30 m derived slope (SW)")

    # Build catalog metadata cleanly
    catalog: dict[str, dict] = {}
    ex_bit = {}
    for bit, (key, label_txt, techs) in enumerate(EXCLUSION_CATALOG):
        catalog[key] = {
            "bit": bit, "bitmask": str(1 << bit), "channel": "exclusion",
            "state": "excluded", "label": label_txt, "technologies": list(techs),
        }
        ex_bit[key] = np.uint64(1 << bit)
    rev_bit = {}
    for bit, (key, label_txt, state) in enumerate(REVIEW_CATALOG):
        catalog[key] = {
            "bit": bit, "bitmask": str(1 << bit), "channel": "review",
            "state": state, "label": label_txt, "technologies": ["wind", "solar"],
        }
        rev_bit[key] = np.uint64(1 << bit)

    # 1. Domain land mask (strictly 105 SW Ontario Mainland + Islands; water excluded!)
    print("[SW Screen] 1/12 Rasterizing Southwestern Ontario 50 m land mask ...", flush=True)
    munis_gdf = clean_geoms(pyogrio.read_dataframe(bnd_path, layer="municipalities").to_crs(CRS))
    land_union_gdf = clean_geoms(pyogrio.read_dataframe(bnd_path, layer="land_union").to_crs(CRS))
    land_mask = burn_geoms(land_union_gdf.geometry.array, all_touched=True)
    land_px = int(np.count_nonzero(land_mask))
    print(f"  Land pixels: {land_px:,} ({land_px * 0.0025:,.1f} km²)", flush=True)

    # Single uint64 accumulation arrays for all exclusions & review flags
    all_ex_bits = np.zeros(SHAPE, dtype="uint64")
    all_rev_bits = np.zeros(SHAPE, dtype="uint64")
    evidence_notes: dict[str, str] = {}

    def apply_ex(key: str, arr: np.ndarray, note: str = "") -> None:
        arr &= land_mask
        all_ex_bits[arr] |= ex_bit[key]
        if note:
            evidence_notes[key] = note
        del arr

    def apply_rev(key: str, arr: np.ndarray, note: str = "") -> None:
        arr &= land_mask
        all_rev_bits[arr] |= rev_bit[key]
        if note:
            evidence_notes[key] = note
        del arr

    # Save OSM power context into screening run dir for clustering grid distance
    osm_power_out = output_dir / "osm_power_context.gpkg"
    for lyr in ("power_lines", "power_polygons", "substation_points"):
        df = pyogrio.read_dataframe(osm_gpkg, layer=lyr)
        pyogrio.write_dataframe(df, osm_power_out, layer=lyr, driver="GPKG", append=False)

    # 2. Settlements + OSM occupied landuse
    print("[SW Screen] 2/12 Burning StatCan Pop Centres, LIO Built-Up & OSM occupied land use ...", flush=True)
    pop_path = admit("data/screening/raw/2026-11-28/osm/statcan_population_centres_2021_ontario.geojson", role="StatCan 2021 Pop Centres")
    pop_gdf = clean_geoms(pyogrio.read_dataframe(pop_path).to_crs(CRS))
    pop_gdf = pop_gdf[pop_gdf.intersects(DOMAIN_BOX)]
    built_rec = provincial["built_up"]
    built_path = admit(built_rec["geojson"], built_rec["sha256"], "LIO Built-up areas")
    built_gdf = clean_geoms(pyogrio.read_dataframe(built_path, bbox=transform_bounds(CRS, "EPSG:4326", *DOMAIN_BOX.bounds, densify_pts=21)).to_crs(CRS))
    built_gdf = built_gdf[built_gdf.intersects(DOMAIN_BOX)]
    dense_mask = burn_geoms(pd.concat([built_gdf[["geometry"]], pop_gdf[["geometry"]]], ignore_index=True).geometry.array, all_touched=True)
    apply_ex("dense_built_up", dense_mask, f"LIO built_up ({len(built_gdf):,}) + StatCan 2021 Pop Centres ({len(pop_gdf):,})")

    occ_gdf = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="occupied_landuse"))
    apply_ex("osm_occupied_landuse", burn_geoms(occ_gdf.geometry.array, all_touched=True), f"OSM occupied landuse polygons ({len(occ_gdf):,})")
    del pop_gdf, built_gdf, occ_gdf

    # 3. AAFC 2025 + Hydrography (Water, Wetlands, Forest/Woodland)
    print("[SW Screen] 3/12 Sampling AAFC 2025 cover + burning OSM/OHN water, wetlands, woodland ...", flush=True)
    crop_rec = rasters["crop_cover"]
    crop_path = admit(crop_rec["raster"], crop_rec["sha256"], "AAFC 2025 Crop & Land Cover")
    lookup_path = admit(crop_rec["class_lookup"]["file"], crop_rec["class_lookup"]["sha256"], "AAFC lookup")
    valid_codes = {int(r["Code"]) for r in csv.DictReader(lookup_path.open(encoding="cp1252"))}
    aafc = sample_aafc_strips(crop_path, land_mask, valid_codes)

    apply_ex("aafc_developed", aafc.pop("aafc_developed"), "AAFC 2025 Urban/Developed & Greenhouses (codes 34, 35)")
    apply_rev("landcover_missing", aafc.pop("landcover_missing"))
    apply_rev("open_cover", aafc.pop("open_cover"))

    wood_osm = pyogrio.read_dataframe(osm_gpkg, layer="wood_polygons")
    wood_mask = aafc.pop("forest_woodland")
    burn_geoms(wood_osm.geometry.array, out=wood_mask, all_touched=True)
    apply_ex("forest_woodland", wood_mask, f"AAFC woodland (200-230) unioned with OSM wood polygons ({len(wood_osm):,})")
    del wood_osm

    water_osm = pyogrio.read_dataframe(osm_gpkg, layer="water_polygons")
    water_ohn, water_ohn_n = stream_gdb_to_mask(source_record("water", additional["water"]), DOMAIN_BOX, all_touched=True)
    water_mask = aafc.pop("water") | water_ohn
    del water_ohn
    burn_geoms(water_osm.geometry.array, out=water_mask, all_touched=True)
    apply_ex("water", water_mask, f"OHN waterbodies ({water_ohn_n:,}) + OSM water ({len(water_osm):,}) + AAFC water (20)")
    del water_osm

    wet_osm = pyogrio.read_dataframe(osm_gpkg, layer="wetland_polygons")
    wet_ohn, wet_ohn_n = stream_gdb_to_mask(source_record("wetlands", additional["wetlands"]), DOMAIN_BOX, all_touched=True)
    wet_mask = aafc.pop("wetlands") | wet_ohn
    del wet_ohn
    burn_geoms(wet_osm.geometry.array, out=wet_mask, all_touched=True)
    apply_ex("wetlands", wet_mask, f"OHN wetlands ({wet_ohn_n:,}) + OSM wetlands ({len(wet_osm):,}) + AAFC wetlands (80, 85)")
    del wet_osm
    gc.collect()

    # 4. Protected, ANSI, Natural Heritage, Specialty Crops, Reserves
    print("[SW Screen] 4/12 Burning Protected areas, ANSI, NHS, Specialty Crops, Reserves ...", flush=True)
    prot_mask = np.zeros(SHAPE, dtype=bool)
    for key in ("protected", "provincial_parks", "conservation_reserves"):
        spec = source_record(key, additional[key])
        sub_m, _ = stream_gdb_to_mask(spec, DOMAIN_BOX, all_touched=True) if str(spec["path"]).endswith(".gdb") else (
            burn_geoms(pyogrio.read_dataframe(spec["path"], layer=spec["layer"], bbox=transform_bounds(CRS, spec["crs"], *DOMAIN_BOX.bounds, densify_pts=21)).to_crs(CRS).geometry.array, all_touched=True), 0
        )
        prot_mask |= sub_m
        del sub_m
    apply_ex("protected", prot_mask, "CPCAD protected + provincial parks + conservation reserves")

    nhs_gdf = clean_geoms(pyogrio.read_dataframe(nhs_path, layer="natural_heritage"))
    apply_ex("natural_heritage", burn_geoms(nhs_gdf.geometry.array, all_touched=True), f"LIO Natural Heritage System ({len(nhs_gdf):,})")
    del nhs_gdf

    for key in ("ansi", "specialty_crops", "reserve"):
        rec = provincial[key]
        p = admit(rec["geojson"], rec["sha256"], rec["title"])
        gdf = clean_geoms(pyogrio.read_dataframe(p).to_crs(CRS))
        gdf = gdf[gdf.intersects(DOMAIN_BOX)]
        apply_ex(key, burn_geoms(gdf.geometry.array, all_touched=True), f"{rec['title']} ({len(gdf):,})")
        del gdf

    # 5. WCO Unwilling Wind Host Municipalities (Wind only)
    print("[SW Screen] 5/12 Burning WCO Sept 2025 unwilling wind host municipalities ...", flush=True)
    wco = read_json(admit("data/public_sources/wco-september-2025.json", role="Sept 2025 WCO unwilling host list"))
    listed_ids = {
        str(e["official_boundary_match"]["id"])
        for e in wco["entries"]
        if e.get("official_boundary_match") and e["official_boundary_match"]["tier"] != "Upper Tier Municipality"
    }
    mun_ids = munis_gdf["MUNID"].astype(str).str.replace(r"\.0$", "", regex=True)
    unw_munis = munis_gdf[mun_ids.isin(listed_ids)]
    apply_ex("unwilling_municipality", burn_geoms(unw_munis.geometry.array, all_touched=True), f"{unw_munis['MUNICIPAL_NAME'].nunique()} WCO directly listed SW municipalities")

    # 6. GGH Agricultural Land Base (Solar) & Non-GGH Official-Plan Ag Review
    print("[SW Screen] 6/12 Burning GGH agricultural designations ...", flush=True)
    ggh_gdf = clean_geoms(pyogrio.read_dataframe(ggh_path, layer="agricultural_land_base"))
    prime_gdf = ggh_gdf[ggh_gdf["Identification"] == "Prime Agricultural Area"]
    cand_gdf = ggh_gdf[ggh_gdf["Identification"] == "Candidate Area"]
    spec_gdf = ggh_gdf[ggh_gdf["Identification"] == "Specialty Crop Area"]
    prime_mask = burn_geoms(prime_gdf.geometry.array, all_touched=True)
    cand_mask = burn_geoms(cand_gdf.geometry.array, all_touched=True)
    spec_mask = burn_geoms(spec_gdf.geometry.array, all_touched=True)

    ggh_muni_mask = burn_geoms(
        munis_gdf[
            munis_gdf["UPPER_TIER_MUNICIPALITY"].isin(GGH_COVERED_REGIONS)
            | munis_gdf["MUNICIPAL_NAME"].isin(GGH_COVERED_REGIONS)
        ].geometry.array,
        all_touched=True,
    )
    ag_rev = prime_mask | cand_mask | (land_mask & ~ggh_muni_mask)
    apply_ex("prime_agricultural_area", prime_mask, f"GGH Prime Agricultural Area ({len(prime_gdf):,} polygons)")
    apply_ex("candidate_agricultural_area", cand_mask, f"GGH Candidate Area ({len(cand_gdf):,} polygons)")
    apply_ex("specialty_crops", spec_mask, f"GGH + LIO Specialty Crop Area ({len(spec_gdf):,} GGH polygons)")
    apply_rev("agriculture_review", ag_rev, "GGH Prime/Candidate Ag or outside GGH boundary (municipal OP ag check required)")
    del ggh_gdf, prime_gdf, cand_gdf, spec_gdf, ggh_muni_mask

    # 7. CLI Soils (Classes 1-3 exclusion + mixed exception + missing/organic/water)
    print("[SW Screen] 7/12 Burning OMAFA CLI Soil Capability polygons ...", flush=True)
    soil_gdf = clean_geoms(pyogrio.read_dataframe(soil_path, layer="soil_cli"))
    sp = soil_predicates(soil_gdf)
    apply_ex("soil_classes_1_3", burn_geoms(soil_gdf[sp["excluded"]].geometry.array, all_touched=True), f"CLI Classes 1-3 ({int(sp['excluded'].sum()):,} polygons)")
    apply_rev("soil_mixed", burn_geoms(soil_gdf[sp["mixed"]].geometry.array, all_touched=True))
    apply_rev("soil_organic", burn_geoms(soil_gdf[sp["organic"]].geometry.array, all_touched=True))
    soil_cov = burn_geoms(soil_gdf.geometry.array, all_touched=True)
    apply_rev("soil_missing", burn_geoms(soil_gdf[sp["missing"]].geometry.array, all_touched=True) | (land_mask & ~soil_cov))
    if sp["water"].any():
        apply_ex("water", burn_geoms(soil_gdf[sp["water"]].geometry.array, all_touched=True))
    del soil_gdf, sp, soil_cov
    gc.collect()

    # 8. Unified Buildings (ODB v3 Parts 1-3 + LIO Buildings + OSM Buildings) via Euclidean Distance Transform
    print("[SW Screen] 8/12 Rasterizing unified ODB v3 + LIO + OSM building footprints ...", flush=True)
    bldg_raw = np.zeros(SHAPE, dtype=bool)
    bldg_counts = {"osm": 0, "lio": 0, "odb": 0}

    osm_bldg = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="buildings"))
    bldg_counts["osm"] = len(osm_bldg)
    burn_geoms(osm_bldg.geometry.array, out=bldg_raw, all_touched=True, chunk_size=50000)
    del osm_bldg

    lio_bldg_rec = provincial["buildings"]
    lio_bldg_path = admit(lio_bldg_rec["geojson"], lio_bldg_rec["sha256"], "LIO mapped building footprints")
    lio_bldg = clean_geoms(pyogrio.read_dataframe(lio_bldg_path, bbox=transform_bounds(CRS, "EPSG:4326", *HALO_BOX.bounds, densify_pts=21)).to_crs(CRS))
    lio_bldg = lio_bldg[lio_bldg.intersects(HALO_BOX)]
    bldg_counts["lio"] = len(lio_bldg)
    burn_geoms(lio_bldg.geometry.array, out=bldg_raw, all_touched=True, chunk_size=50000)
    del lio_bldg

    for odb_src in odb_sources():
        admit(odb_src["path"], odb_src["evidence"]["sha256"], f"StatCan ODB v3 ({odb_src['layer']})")
        q_bb = transform_bounds(CRS, odb_src["crs"], *HALO_BOX.bounds, densify_pts=31)
        for page in source_query_pages(odb_src, q_bb, page_size=50000):
            bldg_counts["odb"] += len(page)
            geoms = _reproject_array(page.geometry.array, odb_src["crs"], CRS)
            burn_geoms(geoms, out=bldg_raw, all_touched=True, chunk_size=50000)
            del page, geoms
        gc.collect()

    print(f"  Building footprints rasterized: {bldg_counts} | Saving building_footprint_mask.tif ...", flush=True)
    with rasterio.open(
        output_dir / "building_footprint_mask.tif", "w", driver="GTiff", width=WIDTH, height=HEIGHT,
        count=1, crs=CRS, transform=TRANSFORM, dtype="uint8", nodata=0, compress="deflate", tiled=True, blockxsize=256, blockysize=256,
    ) as ds:
        ds.write((bldg_raw & land_mask).astype("uint8"), 1)

    print("  Computing exact Euclidean distance transform for 50 m Solar & 550 m Wind clearances ...", flush=True)
    dist_m = distance_transform_edt(~bldg_raw) * float(RESOLUTION)
    del bldg_raw
    apply_ex("building_clearance_solar_50m", dist_m <= solar_bldg_buffer_m, f"{sum(bldg_counts.values()):,} ODB+LIO+OSM footprints + {solar_bldg_buffer_m:g} m clearance")
    apply_ex("building_setback_wind_550m", dist_m <= wind_bldg_buffer_m, f"{sum(bldg_counts.values()):,} ODB+LIO+OSM footprints + {wind_bldg_buffer_m:g} m O. Reg. 359/09 proxy")
    del dist_m
    gc.collect()

    # 9. Unified Roads & Active Railways (ORN + OSM)
    print("[SW Screen] 9/12 Burning ORN + OSM highway/rail (50 m) and local road (20 m) corridors ...", flush=True)
    orn_maj = clean_geoms(pyogrio.read_dataframe(orn_maj_path, layer="major_highways"))
    osm_maj = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="major_highways_rail"))
    maj_arr = concat_geoms(orn_maj, osm_maj)
    apply_ex(
        "highway_railway_corridor_50m",
        burn_buffered_direct(maj_arr, highway_rail_buffer_m, all_touched=False),
        f"ORN major highways ({len(orn_maj):,}) + OSM major highways/rail ({len(osm_maj):,}) buffered {highway_rail_buffer_m:g} m",
    )
    del orn_maj, osm_maj, maj_arr

    roads_spec = source_record("roads", additional["roads"])
    roads_spec["where"] = "ROAD_ELEMENT_TYPE = 'ROAD ELEMENT'"
    roads_spec["filter_columns"] = ["ROAD_ELEMENT_TYPE"]
    orn_local_mask, orn_n = stream_gdb_to_mask(roads_spec, HALO_BOX, buffer_m=local_road_buffer_m, all_touched=True)
    osm_loc = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="local_roads"))
    orn_local_mask |= burn_buffered_direct(osm_loc.geometry.array, local_road_buffer_m, all_touched=True)
    apply_ex("local_road_corridor_20m", orn_local_mask, f"ORN road elements ({orn_n:,}) + OSM local roads ({len(osm_loc):,}) buffered {local_road_buffer_m:g} m")
    del osm_loc
    gc.collect()

    # 10. Airport Grounds Only (0 m outward circle)
    print("[SW Screen] 10/12 Burning Airport & Grid infrastructure ...", flush=True)
    air_rec = provincial["airports"]
    lio_air = clean_geoms(pyogrio.read_dataframe(admit(air_rec["geojson"], air_rec["sha256"], air_rec["title"])).to_crs(CRS))
    lio_air = lio_air[lio_air.intersects(HALO_BOX)]
    osm_ap = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="aeroway_polygons"))
    osm_al = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="aeroway_lines"))
    osm_hp = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="helipad_points"))
    aero_mask = (
        burn_geoms(concat_geoms(lio_air, osm_ap), all_touched=True)
        | burn_buffered_direct(osm_al.geometry.array, 30.0, all_touched=True)
        | burn_buffered_direct(osm_hp.geometry.array, 30.0, all_touched=True)
    )
    apply_ex("airport_footprint", aero_mask, f"LIO airports ({len(lio_air)}) + OSM aeroways ({len(osm_ap)} poly / {len(osm_al)} lines)")
    apply_rev("aviation_review", land_mask.copy())
    del lio_air, osm_ap, osm_al, osm_hp

    # 11. Energy & Grid Equipment / ROWs
    canvec_st = clean_geoms(pyogrio.read_dataframe(canvec_path, layer="canvec_stations"))
    osm_pp = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="power_polygons"))
    osm_sub = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="substation_points"))
    osm_wt = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="wind_turbines_points"))
    osm_pl = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="power_lines"))

    lio_wt = clean_geoms(pyogrio.read_dataframe(admit(provincial["wind_turbines"]["geojson"], provincial["wind_turbines"]["sha256"], "Wind turbines")).to_crs(CRS))
    lio_wt = lio_wt[lio_wt.intersects(HALO_BOX)]
    lio_hs = clean_geoms(pyogrio.read_dataframe(admit(provincial["hydro_sites"]["geojson"], provincial["hydro_sites"]["sha256"], "Electrical stations")).to_crs(CRS))
    lio_hs = lio_hs[lio_hs.intersects(HALO_BOX)]
    lio_hl = clean_geoms(pyogrio.read_dataframe(admit(provincial["hydro_lines"]["geojson"], provincial["hydro_lines"]["sha256"], "Power lines")).to_crs(CRS))
    lio_hl = lio_hl[lio_hl.intersects(HALO_BOX)]
    for col in ("CLASS_SUBTYPE", "HYDRO_LINE_TYPE", "FEATURE_TYPE", "TYPE"):
        if col in lio_hl.columns:
            lio_hl = lio_hl[~lio_hl[col].astype(str).str.contains("Submerged", case=False)]

    grid_mask = (
        burn_geoms(concat_geoms(canvec_st, osm_pp), all_touched=True)
        | burn_buffered_direct(concat_geoms(lio_wt, osm_wt), 100.0, all_touched=True)
        | burn_buffered_direct(concat_geoms(lio_hs, osm_sub), 40.0, all_touched=True)
        | burn_buffered_direct(concat_geoms(lio_hl, osm_pl), 30.0, all_touched=True)
    )
    apply_ex("energy_grid_footprint", grid_mask, "CanVec/OSM substations, existing wind turbines (100 m), onshore HV ROW (30 m)")
    del canvec_st, osm_pp, osm_sub, osm_wt, osm_pl, lio_wt, lio_hs, lio_hl

    # 12. Streams, Slope, & Crown Land Review Flags
    print("[SW Screen] 11/12 Burning streams, slope & CLUPA Crown review flags ...", flush=True)
    ww_osm = clean_geoms(pyogrio.read_dataframe(osm_gpkg, layer="waterways"))
    apply_rev("streams", burn_geoms(ww_osm.geometry.array, all_touched=True), f"OSM rivers/streams/canals ({len(ww_osm):,})")
    apply_rev("slope_review", land_mask.copy())
    del ww_osm

    crown_rec = read_json(admit("data/screening/manifests/additional_crown.json", role="CLUPA Crown land"))["layers"]["clupa_primary"]
    crown_path = admit(crown_rec["geojson"], crown_rec["sha256"], "CLUPA primary areas")
    crown_gdf = clean_geoms(pyogrio.read_dataframe(crown_path, bbox=transform_bounds(CRS, "EPSG:4326", *DOMAIN_BOX.bounds, densify_pts=21), columns=["POLICY_IDENT"]).to_crs(CRS))
    crown_gdf = crown_gdf[crown_gdf.intersects(DOMAIN_BOX)]
    apply_rev("crown_policy_unresolved", burn_geoms(crown_gdf.geometry.array, all_touched=True), f"CLUPA primary policy areas intersecting SW ({len(crown_gdf):,})")
    del crown_gdf

    # Build Evidence Inventory directly from the exact accumulated bitmasks
    evidence_summary: dict[str, dict] = {}
    for key, label_txt, _ in EXCLUSION_CATALOG:
        px = int(np.count_nonzero((all_ex_bits & ex_bit[key]) != 0))
        evidence_summary[key] = {
            "channel": "exclusion",
            "pixels": px,
            "area_km2": round(px * 0.0025, 4),
            "note": evidence_notes.get(key, label_txt),
        }
    for key, label_txt, _ in REVIEW_CATALOG:
        if key == "below_minimum_patch_area":
            continue
        px = int(np.count_nonzero((all_rev_bits & rev_bit[key]) != 0))
        evidence_summary[key] = {
            "channel": "review",
            "pixels": px,
            "area_km2": round(px * 0.0025, 4),
            "note": evidence_notes.get(key, label_txt),
        }

    def write_tif(name: str, arr: np.ndarray, nodata: int = 0) -> None:
        with rasterio.open(
            output_dir / name, "w", driver="GTiff", width=WIDTH, height=HEIGHT, count=1,
            crs=CRS, transform=TRANSFORM, dtype=arr.dtype, nodata=nodata,
            compress="deflate", tiled=True, blockxsize=256, blockysize=256,
        ) as ds:
            ds.write(arr, 1)

    print("[SW Screen] 12/12 Applying technology-specific exclusions & min contiguous patch filter ...", flush=True)
    counts: dict[str, dict] = {}
    min_ha_by_tech = {"solar": min_solar_ha, "wind": min_wind_ha}
    px_km2 = (RESOLUTION ** 2) / 1e6

    for tech in ("wind", "solar"):
        tech_mask_val = np.uint64(0)
        ex_counts: dict[str, int] = {}
        for key, _, techs in EXCLUSION_CATALOG:
            if tech in techs:
                tech_mask_val |= ex_bit[key]
                ex_counts[key] = evidence_summary[key]["pixels"]
            else:
                ex_counts[key] = 0

        tech_ex_bits = np.where(land_mask, all_ex_bits & tech_mask_val, np.uint64(0))
        excluded = land_mask & (tech_ex_bits != 0)
        open_raw = land_mask & (~excluded)
        raw_green_px = int(np.count_nonzero(open_raw))

        min_ha = min_ha_by_tech[tech]
        min_pixels = int(round((min_ha * 10_000.0) / (RESOLUTION ** 2)))
        comp_labels, n_comp = nd_label(open_raw)
        if n_comp > 0 and min_pixels > 1:
            comp_sizes = np.bincount(comp_labels.ravel(), minlength=n_comp + 1)
            keep_lookup = np.zeros(n_comp + 1, dtype=bool)
            keep_lookup[1:] = comp_sizes[1:] >= min_pixels
            viable_mask = keep_lookup[comp_labels]
            small_mask = open_raw & (~viable_mask)
        else:
            viable_mask = open_raw
            small_mask = np.zeros(SHAPE, dtype=bool)
        del comp_labels

        status = np.zeros(SHAPE, dtype="uint8")
        status[excluded] = 1
        status[small_mask] = 2
        status[viable_mask] = 3

        tech_rev_bits = np.where(land_mask, all_rev_bits, np.uint64(0))
        tech_rev_bits[small_mask] |= rev_bit["below_minimum_patch_area"]

        rev_counts = {key: evidence_summary[key]["pixels"] for key, _, _ in REVIEW_CATALOG if key != "below_minimum_patch_area"}
        rev_counts["below_minimum_patch_area"] = int(np.count_nonzero(small_mask))

        retained_labels, retained_patches = nd_label(viable_mask)
        write_tif(f"{tech}_status.tif", status, nodata=0)
        write_tif(f"{tech}_exclusions.tif", tech_ex_bits, nodata=0)
        write_tif(f"{tech}_reviews.tif", tech_rev_bits, nodata=0)
        write_tif(f"{tech}_patches.tif", retained_labels.astype("int32"), nodata=0)

        counts[tech] = {
            "domain": land_px,
            "excluded": int(np.count_nonzero(status == 1)),
            "unresolved": int(np.count_nonzero(status == 2)),
            "potential": int(np.count_nonzero(status == 3)),
            "raw_potential_before_min_patch_km2": round(raw_green_px * px_km2, 4),
            "sub_threshold_sliver_km2": round(int(np.count_nonzero(small_mask)) * px_km2, 4),
            "retained_potential_km2": round(int(np.count_nonzero(status == 3)) * px_km2, 4),
            "minimum_contiguous_patch_ha": min_ha,
            "minimum_contiguous_pixels": min_pixels,
            "retained_contiguous_patches": int(retained_patches),
            "exclusion_reasons": ex_counts,
            "review_reasons": rev_counts,
        }
        print(
            f"[SW · {tech.upper()}] Land: {land_px * px_km2:,.1f} km² | Raw open: {counts[tech]['raw_potential_before_min_patch_km2']:,.2f} km² -> "
            f"Filtered slivers (<{min_ha:g} ha): {counts[tech]['sub_threshold_sliver_km2']:,.2f} km² -> "
            f"Retained viable: {counts[tech]['retained_potential_km2']:,.2f} km² across {retained_patches:,} patches",
            flush=True,
        )
        del status, tech_ex_bits, tech_rev_bits, retained_labels, excluded, open_raw, viable_mask, small_mask

    study_cfg = {
        "schema_version": 1,
        "study_id": "southwestern-ontario-osm-50m-v1",
        "name": "Southwestern Ontario · OSM + Realistic Clearances (50 m)",
        "node_prefix": "SW",
        "crs": CRS,
        "bounds": list(BOUNDS),
        "cell_size_m": 5000,
        "sample_m": RESOLUTION,
        "sw_manifest": relative(sw_manifest_path),
        "osm_rules": {
            "osm_landuse_excluded": True,
            "aafc_developed_excluded": True,
            "statcan_pop_centres_excluded": True,
            "airport_buffer_m": 0,
            "solar_building_clearance_m": solar_bldg_buffer_m,
            "wind_building_setback_m": wind_bldg_buffer_m,
            "highway_railway_row_m": highway_rail_buffer_m,
            "local_road_row_m": local_road_buffer_m,
            "min_patch_solar_ha": min_solar_ha,
            "min_patch_wind_ha": min_wind_ha,
        },
        "municipalities_count": int(munis_gdf["MUNICIPAL_NAME"].nunique()),
        "land_area_km2": round(land_px * px_km2, 2),
    }
    write_json(output_dir / "Study Config.json", study_cfg)
    write_json(output_dir / "Evidence Inventory.json", evidence_summary)
    write_json(output_dir / "Source Inputs.json", inputs_log)
    write_json(output_dir / "Reason Catalog.json", catalog)

    after_map = check_map_unchanged()
    if before_map != after_map:
        raise RuntimeError("Protected main map files changed unexpectedly")

    files = {p.name: sha256(p) for p in sorted(output_dir.iterdir()) if p.is_file()}
    run_record = {
        "schema_version": 1,
        "run_id": output_dir.name,
        "created_utc": utc_now(),
        "elapsed_seconds": round(time.time() - t_start, 1),
        "public_sources_only": True,
        "mode": "osm_hybrid_reviewed_screen_no_scores",
        "study_key": "sw_ontario",
        "study_name": study_cfg["name"],
        "study_config": relative(output_dir / "Study Config.json"),
        "osm_rules": study_cfg["osm_rules"],
        "grid": {
            "crs": CRS,
            "bounds": list(BOUNDS),
            "resolution_m": RESOLUTION,
            "width": WIDTH,
            "height": HEIGHT,
            "transform": list(TRANSFORM)[:6],
        },
        "counts": counts,
        "files": files,
        "map_protection": after_map,
    }
    write_json(output_dir / "run.json", run_record)
    print(f"[SW Screen] Complete in {run_record['elapsed_seconds']}s -> {relative(output_dir)}", flush=True)
    return run_record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs" / "screening" / "2026-11-29-sw-ontario-osm-01")
    parser.add_argument("--min-solar-ha", type=float, default=5.0)
    parser.add_argument("--min-wind-ha", type=float, default=25.0)
    args = parser.parse_args()
    run_screen(
        output_dir=args.output,
        min_solar_ha=args.min_solar_ha,
        min_wind_ha=args.min_wind_ha,
    )


if __name__ == "__main__":
    main()
