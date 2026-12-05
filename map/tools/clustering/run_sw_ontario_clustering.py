"""Build Southwestern Ontario candidate tables, Connected Ward + HDBSCAN REZ clusters,
county/shared-grid summaries, and an interactive 4-stage Folium viewer.

Reads ONLY the completed 50 m SW Ontario screening run (outputs/screening/2026-11-29-sw-ontario-osm-01)
and cached SW inputs. Never mutates historical runs or protected main-map baselines.
"""
from __future__ import annotations

import argparse
import base64
import csv
from datetime import datetime
import gc
from html import escape
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote
from zoneinfo import ZoneInfo

import folium
from branca.element import Element
import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image
import pyogrio
from pyproj import Transformer
import rasterio
from rasterio.features import shapes
from rasterio.transform import Affine, array_bounds, from_origin
from rasterio.warp import Resampling, calculate_default_transform, reproject
from rasterio.windows import Window
import shapely
from shapely.geometry import mapping, shape
from shapely.ops import transform as project

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".clustering_dependencies"))
sys.path.insert(0, str(ROOT / "tools/clustering"))
sys.path.insert(0, str(ROOT / "tools/screening"))
sys.path.insert(0, str(ROOT))

from scipy.ndimage import label as nd_label  # noqa: E402
from sklearn.cluster import HDBSCAN  # noqa: E402
from sklearn.metrics import pairwise_distances  # noqa: E402

from build_map import carto_browser_key  # noqa: E402
from build_screened_report import COLORS, CSS, STATUS_RGB, parent_geojson  # noqa: E402
from build_screened_table import STATUS_NAMES, fragment_review_flags  # noqa: E402
from cluster_locations import connected_components  # noqa: E402
from cluster_screened import (  # noqa: E402
    feature_partition,
    geographic_partition,
    graph_from_raster,
    summaries,
    weighted_features,
)
from common import check_map_unchanged, owned, read_json, relative, sha256, write_json  # noqa: E402
from run_osm_screened_clustering import MW_PER_KM2, hdbscan_summaries  # noqa: E402

CRS = "EPSG:26917"
SAMPLE_M = 50
PARENT_M = 5000
PER_PARENT = PARENT_M // SAMPLE_M  # 100 px


def round_coords(obj, decimals: int = 4):
    if isinstance(obj, list):
        return [round_coords(item, decimals) for item in obj]
    if isinstance(obj, tuple):
        return [round_coords(item, decimals) for item in obj]
    if isinstance(obj, float):
        v = round(obj, decimals)
        return 0.0 if v == -0.0 else v
    return obj


def simplify_and_project_wgs84(geoms: list | np.ndarray, tol_m: float, decimals: int = 4) -> list[dict]:
    """Simplify metric polygons/multipolygons carefully and serialize compact WGS84 geometry dicts."""
    tr = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
    out = []
    for raw_g in geoms:
        g = raw_g
        if tol_m > 0:
            s = g.simplify(tol_m, preserve_topology=True)
            if s is not None and not s.is_empty:
                if not s.is_valid:
                    s = shapely.make_valid(s)
                if s is not None and not s.is_empty and s.area > 0:
                    g = s
        gw = project(tr.transform, g)
        m = mapping(gw)
        m["coordinates"] = round_coords(m["coordinates"], decimals)
        out.append(m)
    return out


def sw_fragment_labels(status: np.ndarray, bounds: list[float], node_prefix: str = "SW") -> tuple[np.ndarray, list[dict], list[dict]]:
    """Keep 4-connected status-3 fragments inside 5 km x 5 km parent tiles (<prefix>-Rrr-Ccc-Ffff)."""
    width = int(round((bounds[2] - bounds[0]) / PARENT_M))
    height = int(round((bounds[3] - bounds[1]) / PARENT_M))
    if status.shape != (height * PER_PARENT, width * PER_PARENT):
        raise ValueError(f"Status raster shape {status.shape} disagrees with {height}x{width} parent tiles")

    result = np.zeros(status.shape, dtype="int32")
    rows: list[dict] = []
    parents: list[dict] = []
    px_area_km2 = (SAMPLE_M ** 2) / 1e6
    tile_px = PER_PARENT * PER_PARENT

    for rr in range(height):
        ys = slice(rr * PER_PARENT, (rr + 1) * PER_PARENT)
        for cc in range(width):
            xs = slice(cc * PER_PARENT, (cc + 1) * PER_PARENT)
            tile = status[ys, xs]
            land_px = int(np.count_nonzero(tile > 0))
            if land_px == 0:
                continue
            local, count = nd_label(tile == 3)
            parent = f"{node_prefix}-R{rr:02d}-C{cc:02d}"
            summary = {"cell_id": parent, "row": rr, "col": cc, "node_count": int(count)}
            for code, name in STATUS_NAMES.items():
                px = int(np.count_nonzero(tile == code))
                summary[name + "_fraction"] = round(px / land_px, 6)
                summary[name + "_area_km2"] = round(px * px_area_km2, 4)
            parents.append(summary)
            if not count:
                continue
            offset = len(rows)
            result[ys, xs] = np.where(local > 0, local + offset, 0)
            sizes = np.bincount(local.ravel(), minlength=count + 1)
            for idx in range(1, count + 1):
                node_id = f"{parent}-F{idx:03d}"
                px_c = int(sizes[idx])
                area_km2 = px_c * px_area_km2
                rows.append({
                    "cell_id": node_id,
                    "node_id": node_id,
                    "parent_cell_id": parent,
                    "row": rr,
                    "col": cc,
                    "fragment_index": idx,
                    "pixel_count": px_c,
                    "area_km2": area_km2,
                    "fragment_area_km2": area_km2,
                    "parent_potential_fraction": summary["potential_fraction"],
                })
    return result, rows, parents


def extract_fragment_geometries(labels: np.ndarray, transform, rows: list[dict]) -> np.ndarray:
    """Vectorize all status-3 pixels directly to Shapely geometries ordered 1..N."""
    n = len(rows)
    if n == 0:
        return np.empty(0, dtype=object)
    parts: list[list] = [[] for _ in range(n)]
    for geom_dict, val in shapes(labels, mask=(labels > 0), transform=transform, connectivity=4):
        idx = int(val) - 1
        parts[idx].append(shape(geom_dict))
    geometries = np.empty(n, dtype=object)
    for i, plist in enumerate(parts):
        if not plist:
            raise ValueError(f"Missing rasterized geometry for node index {i + 1}")
        g = plist[0] if len(plist) == 1 else shapely.union_all(plist)
        if not g.is_valid:
            g = shapely.make_valid(g)
        geometries[i] = g
    expected = np.asarray([r["area_km2"] * 1e6 for r in rows])
    actual = shapely.area(geometries)
    if not np.allclose(actual, expected, rtol=0, atol=1.0):
        raise ValueError(f"Geometry area differs from pixel area: max diff {np.max(np.abs(actual - expected)):.2f} m²")
    return geometries


def sample_at_active_pixels(
    raster_path: Path,
    rows_px: np.ndarray,
    cols_px: np.ndarray,
    bounds: list[float],
    same_grid: bool = False,
) -> np.ndarray:
    """Sample a raster strictly at surviving status-3 pixel coordinates (low RAM)."""
    n_px = len(rows_px)
    if n_px == 0:
        return np.empty(0, dtype="float64")
    with rasterio.open(raster_path) as ds:
        if same_grid:
            rmin, rmax = int(rows_px.min()), int(rows_px.max())
            cmin, cmax = int(cols_px.min()), int(cols_px.max())
            arr = ds.read(1, window=Window(cmin, rmin, cmax - cmin + 1, rmax - rmin + 1), masked=False)
            return arr[rows_px - rmin, cols_px - cmin].astype("float64")
        x = bounds[0] + (cols_px + 0.5) * SAMPLE_M
        y = bounds[3] - (rows_px + 0.5) * SAMPLE_M
        tr = Transformer.from_crs(CRS, ds.crs, always_xy=True)
        sx, sy = tr.transform(x, y)
        inv = ~ds.transform
        sc = np.floor(inv.a * sx + inv.b * sy + inv.c).astype("int64")
        sr = np.floor(inv.d * sx + inv.e * sy + inv.f).astype("int64")
        valid = (sr >= 0) & (sc >= 0) & (sr < ds.height) & (sc < ds.width)
        if not valid.any():
            return np.full(n_px, np.nan, dtype="float64")
        rmin, rmax = int(sr[valid].min()), int(sr[valid].max())
        cmin, cmax = int(sc[valid].min()), int(sc[valid].max())
        arr = ds.read(1, window=Window(cmin, rmin, cmax - cmin + 1, rmax - rmin + 1), masked=True)
        out = np.full(n_px, np.nan, dtype="float64")
        out[valid] = arr[sr[valid] - rmin, sc[valid] - cmin].astype("float64").filled(np.nan)
        return out


def bincount_mean_with_fallback(vals: np.ndarray, lbl_px: np.ndarray, n: int) -> np.ndarray:
    """Area-weighted pixel mean per fragment, filling rare edge NaNs per-fragment cleanly."""
    if n == 0:
        return np.empty(0, dtype="float64")
    ok = np.isfinite(vals)
    sums = np.bincount(lbl_px[ok], weights=vals[ok], minlength=n + 1)[1:]
    cnts = np.bincount(lbl_px[ok], minlength=n + 1)[1:]
    out = np.full(n, np.nan, dtype="float64")
    has = cnts > 0
    out[has] = sums[has] / cnts[has]
    return out


def build_sw_technology(tech: str, screening_dir: Path, out_root: Path, sw_manifest: dict, rasters: dict, provincial: dict) -> dict:
    folder = out_root / tech
    if (folder / "location_table.json").exists():
        raise FileExistsError(f"Refusing to overwrite {folder}")
    folder.mkdir(parents=True, exist_ok=True)

    study_cfg = read_json(screening_dir / "Study Config.json")
    screen_run = read_json(screening_dir / "run.json")
    catalog = read_json(screening_dir / "Reason Catalog.json")
    bounds = study_cfg["bounds"]
    transform = from_origin(bounds[0], bounds[3], SAMPLE_M, SAMPLE_M)

    node_prefix = str(study_cfg.get("node_prefix", "SW"))
    print(f"[{node_prefix} Table · {tech.upper()}] Reading status & building 5 km parent fragments ...", flush=True)
    with rasterio.open(screening_dir / f"{tech}_status.tif") as ds:
        status = ds.read(1)
    labels, rows, parents = sw_fragment_labels(status, bounds, node_prefix=node_prefix)
    n = len(rows)
    counts_px = {name: int(np.count_nonzero(status == code)) for code, name in STATUS_NAMES.items()}

    with rasterio.open(
        folder / "status.tif", "w", driver="GTiff", height=status.shape[0], width=status.shape[1],
        count=1, dtype="uint8", crs=CRS, transform=transform, nodata=0, compress="deflate", tiled=True,
    ) as ds:
        ds.write(status, 1)
    with rasterio.open(
        folder / "node_labels.tif", "w", driver="GTiff", height=labels.shape[0], width=labels.shape[1],
        count=1, dtype="int32", crs=CRS, transform=transform, nodata=0, compress="deflate", tiled=True,
    ) as ds:
        ds.write(labels, 1)
    del status

    print(f"  {n:,} candidate fragments ({counts_px['potential'] * 0.0025:,.2f} km²) across {len(parents):,} land tiles", flush=True)
    geometries = extract_fragment_geometries(labels, transform, rows)

    columns: list[dict] = []
    frame = pd.DataFrame(rows) if n else pd.DataFrame()

    def def_col(key: str, label_txt: str, unit: str = "", desc: str = "", src: str = "", role: str = "context", kind: str = "numeric"):
        columns.append({"key": key, "label": label_txt, "unit": unit, "description": desc, "source": src, "role": role, "type": kind})

    def add_col(key: str, values, label_txt: str, unit: str = "", desc: str = "", src: str = "", role: str = "context", kind: str = "numeric"):
        frame[key] = values if n else pd.Series(dtype="object" if kind in {"text", "categorical"} else "float64")
        def_col(key, label_txt, unit, desc, src, role, kind)

    for key, unit, desc, kind in [
        ("cell_id", "", "Stable fragment identifier within 5 km parent tile", "text"),
        ("node_id", "", "Matching node label raster identifier", "text"),
        ("parent_cell_id", "", "5 km parent cell identifier", "text"),
        ("row", "zero-based index", "5 km parent row index", "numeric"),
        ("col", "zero-based index", "5 km parent column index", "numeric"),
        ("fragment_index", "", "4-connected fragment index inside 5 km tile", "numeric"),
        ("pixel_count", "50 m samples", "Retained status-3 50 m pixel count", "numeric"),
        ("area_km2", "km²", "Retained fragment area", "numeric"),
        ("fragment_area_km2", "km²", "Retained fragment area (alias)", "numeric"),
        ("parent_potential_fraction", "fraction 0–1", "Viable share of land pixels in 5 km parent tile", "numeric"),
    ]:
        def_col(key, key.replace("_", " ").title(), unit, desc, "SW Ontario 50 m grid", "identifier", kind)
        if not n:
            frame[key] = pd.Series(dtype="object" if kind == "text" else "float64")

    # Coordinates
    points = shapely.point_on_surface(geometries) if n else np.empty(0, dtype=object)
    if n:
        x_pt, y_pt = shapely.get_x(points), shapely.get_y(points)
        lon_pt, lat_pt = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True).transform(x_pt, y_pt)
    else:
        x_pt = y_pt = lon_pt = lat_pt = []
    for key, vals, unit in [
        ("easting_m", x_pt, "metres, EPSG:26917"),
        ("northing_m", y_pt, "metres, EPSG:26917"),
        ("longitude", lon_pt, "decimal degrees"),
        ("latitude", lat_pt, "decimal degrees"),
    ]:
        add_col(key, vals, "Representative " + key, unit, "Point on retained fragment surface", "Derived fragment geometry", "identifier")

    # Pixel-level raster sampling (ONLY active pixels!)
    rows_px, cols_px = np.nonzero(labels > 0)
    lbl_px = labels[rows_px, cols_px] if n else np.empty(0, dtype="int32")

    wind_vals = sample_at_active_pixels(owned(rasters["wind"]["raster"]), rows_px, cols_px, bounds)
    solar_vals = sample_at_active_pixels(owned(rasters["solar"]["raster"]), rows_px, cols_px, bounds)
    slope_path = owned(sw_manifest["external_acquisitions"]["mrdem_slope"]["slope_path"])
    slope_vals = sample_at_active_pixels(slope_path, rows_px, cols_px, bounds)
    bldg_vals = sample_at_active_pixels(screening_dir / "building_footprint_mask.tif", rows_px, cols_px, bounds, same_grid=True)

    add_col("wind_mean_mps", bincount_mean_with_fallback(wind_vals, lbl_px, n), "Mean wind speed at 100 m", "m/s", "Global Wind Atlas 4.0 mean over retained 50 m pixels", rasters["wind"]["source_reference"])
    add_col("solar_ghi_kwh_m2_day", bincount_mean_with_fallback(solar_vals, lbl_px, n), "Annual daily solar GHI", "kWh/m²/day", "NRCan GHI mean over retained 50 m pixels", rasters["solar"]["source_reference"])
    add_col("slope_mean_deg", bincount_mean_with_fallback(slope_vals, lbl_px, n), "Mean terrain slope", "degrees", "NRCan MRDEM 30 m slope mean over retained 50 m pixels", "https://open.canada.ca/data/en/dataset/18752265-bda3-498c-a4ba-9dfe68cb98da")
    add_col("building_footprint_fraction", bincount_mean_with_fallback(bldg_vals, lbl_px, n), "Building footprint overlap", "fraction 0–1", "Combined ODB+LIO+OSM building footprint pixel share (must be 0)", "Building inventories")

    # AAFC 2025 Land cover shares
    crop_rec = rasters["crop_cover"]
    crop_vals = sample_at_active_pixels(owned(crop_rec["raster"]), rows_px, cols_px, bounds)
    lookup_path = owned(crop_rec["class_lookup"]["file"])
    codes = {int(r["Code"]) for r in csv.DictReader(lookup_path.open(encoding="cp1252"))} - {10}
    lc_groups = {
        "water": crop_vals == 20,
        "developed": np.isin(crop_vals, [34, 35]),
        "forest": np.isin(crop_vals, [200, 210, 220, 230]),
        "wetland": np.isin(crop_vals, [80, 85]),
        "agriculture": (crop_vals >= 120) & (crop_vals <= 199),
        "shrub_grass_bare": np.isin(crop_vals, [30, 50, 60, 110]),
        "unknown": ~np.isin(crop_vals, list(codes)),
    }
    for lname, lmask in lc_groups.items():
        add_col(
            f"lc_{lname}_fraction",
            bincount_mean_with_fallback(lmask.astype("float64"), lbl_px, n),
            f"Land cover: {lname.replace('_', ' ')}",
            "fraction 0–1",
            "AAFC 2025 share at retained 50 m pixels",
            crop_rec["source_reference"],
        )
    del wind_vals, solar_vals, slope_vals, bldg_vals, crop_vals

    # Vector joins & Grid proximity
    bnd_gpkg = owned(sw_manifest["local_preparations"]["boundary"]["path"])
    munis = pyogrio.read_dataframe(bnd_gpkg, layer="municipalities").to_crs(CRS)
    wco = read_json(owned("data/public_sources/wco-september-2025.json"))
    listed_ids = {
        str(e["official_boundary_match"]["id"])
        for e in wco["entries"]
        if e.get("official_boundary_match") and e["official_boundary_match"]["tier"] != "Upper Tier Municipality"
    }

    muni_names, upper_names, muni_ids, host_records = [], [], [], []
    unw_frac = np.zeros(n, dtype=float)
    if n:
        munis["mid_str"] = munis["MUNID"].astype(str).str.replace(r"\.0$", "", regex=True)
        muni_tree = shapely.STRtree(munis.geometry.array)
        for pt in points:
            ix = muni_tree.query(pt, predicate="intersects")
            if len(ix):
                j = sorted(ix, key=lambda k: str(munis.iloc[k]["mid_str"]))[0]
                row_m = munis.iloc[j]
                mid = str(row_m["mid_str"])
                muni_names.append(str(row_m["MUNICIPAL_NAME"]))
                up = row_m.get("UPPER_TIER_MUNICIPALITY")
                upper_names.append(str(up) if up and str(up) != "None" and not pd.isna(up) else str(row_m["MUNICIPAL_NAME"]))
                muni_ids.append(mid)
                host_records.append("Direct-listed unwilling (wind)" if mid in listed_ids else "No direct listing; support unverified")
            else:
                # Near shoreline/edge, snap nearest municipality only within 250 m; otherwise Unorganized Territory
                idx_near, dist_arr = muni_tree.query_nearest(pt, return_distance=True, all_matches=False)
                if len(idx_near) and float(dist_arr[0]) <= 250.0:
                    row_m = munis.iloc[int(idx_near[0])]
                    mid = str(row_m["mid_str"])
                    muni_names.append(str(row_m["MUNICIPAL_NAME"]))
                    up = row_m.get("UPPER_TIER_MUNICIPALITY")
                    upper_names.append(str(up) if up and str(up) != "None" and not pd.isna(up) else str(row_m["MUNICIPAL_NAME"]))
                    muni_ids.append(mid)
                    host_records.append("Direct-listed unwilling (wind)" if mid in listed_ids else "No direct listing; support unverified")
                else:
                    muni_names.append("Unorganized Territory")
                    upper_names.append("Unorganized Territory")
                    muni_ids.append("UNORG")
                    host_records.append("Unorganized territory (no municipal council)")

        unw_munis = munis[munis["mid_str"].isin(listed_ids)]
        if len(unw_munis):
            utree = shapely.STRtree(unw_munis.geometry.array)
            areas_m2 = frame["area_km2"].to_numpy(dtype=float) * 1e6
            for i, frag in enumerate(geometries):
                ix = utree.query(frag, predicate="intersects")
                if len(ix):
                    u_geom = shapely.union_all(shapely.intersection(unw_munis.geometry.array[ix], frag))
                    unw_frac[i] = min(1.0, float(u_geom.area) / areas_m2[i])

    add_col("municipality", muni_names, "Municipality", "", "Municipality containing representative point", "Geospatial Ontario", kind="text")
    add_col("upper_tier_municipality", upper_names, "Upper-tier / single-tier region", "", "County or single-tier region", "Geospatial Ontario", kind="text")
    add_col("municipal_id", muni_ids, "Municipal ID", "", "MUNID identifier", "Geospatial Ontario", kind="text")
    add_col("wind_host_record", host_records, "Wind host record (Sept 2025 WCO)", "", "WCO Sept 2025 listing status", wco["source"]["url"], kind="text")
    add_col("wind_unwilling_fraction", unw_frac, "Unwilling wind host overlap", "fraction 0–1", "Share inside WCO listed municipality", wco["source"]["url"])

    # Soil CLI1 dominant polygon
    soil_path = owned(sw_manifest["external_acquisitions"]["soil_cli"]["path"])
    soil = pyogrio.read_dataframe(soil_path, layer="soil_cli", columns=["CLI1", "CLI2", "CLI3", "PERCENT1", "PERCENT2", "PERCENT3"]).to_crs(CRS)
    soil_cli1, soil_comp, soil_cov = [], [], np.zeros(n, dtype=float)
    if n and len(soil):
        stree = shapely.STRtree(soil.geometry.array)
        areas_m2 = frame["area_km2"].to_numpy(dtype=float) * 1e6
        for i, frag in enumerate(geometries):
            ix = stree.query(frag, predicate="intersects")
            if not len(ix):
                soil_cli1.append("UNKNOWN")
                soil_comp.append("")
                continue
            pieces = shapely.intersection(soil.geometry.array[ix], frag)
            p_areas = shapely.area(pieces)
            if float(np.max(p_areas)) <= 0:
                soil_cli1.append("UNKNOWN")
                soil_comp.append("")
                continue
            best = soil.iloc[ix[int(np.argmax(p_areas))]]
            val = str(best["CLI1"]).strip().removesuffix(".0")
            soil_cli1.append(val if val in {"1", "2", "3", "4", "5", "6", "7", "O", "W"} else "UNKNOWN")
            soil_comp.append("; ".join(f"{best.get('CLI'+str(k),'?')}:{best.get('PERCENT'+str(k),'?')}%" for k in (1, 2, 3)))
            soil_cov[i] = min(1.0, float(shapely.union_all(pieces).area) / areas_m2[i])
    del soil
    add_col("soil_cli1_dominant_polygon", soil_cli1, "Soil CLI1 dominant polygon", "", "Categorical CLI1 class of largest overlapping soil polygon", "OMAFA Soil Survey", kind="categorical")
    add_col("soil_components_dominant_polygon", soil_comp, "Soil components", "", "Published CLI components", "OMAFA Soil Survey", kind="text")
    add_col("soil_mapping_fraction", soil_cov, "Soil mapping coverage", "fraction 0–1", "Share covered by mapped soil survey", "OMAFA Soil Survey", role="quality")

    # Grid proximity (LIO + OSM)
    sw_box = shapely.box(bounds[0] - 20000.0, bounds[1] - 20000.0, bounds[2] + 20000.0, bounds[3] + 20000.0)
    lio_lines = pyogrio.read_dataframe(owned(provincial["hydro_lines"]["geojson"])).to_crs(CRS)
    lio_lines = lio_lines[lio_lines.intersects(sw_box)]
    for c in ("CLASS_SUBTYPE", "HYDRO_LINE_TYPE", "FEATURE_TYPE", "TYPE"):
        if c in lio_lines.columns:
            lio_lines = lio_lines[~lio_lines[c].astype(str).str.contains("Submerged", case=False)]
    lio_sites = pyogrio.read_dataframe(owned(provincial["hydro_sites"]["geojson"])).to_crs(CRS)
    lio_sites = lio_sites[lio_sites.intersects(sw_box)]

    osm_gpkg = screening_dir / "osm_power_context.gpkg"
    osm_layers = set(pyogrio.list_layers(osm_gpkg)[:, 0].tolist())
    osm_lines = pyogrio.read_dataframe(osm_gpkg, layer="power_lines") if "power_lines" in osm_layers else gpd.GeoDataFrame(geometry=[], crs=CRS)
    osm_site_parts = []
    for lyr in ("power_polygons", "substation_points"):
        if lyr in osm_layers:
            df = pyogrio.read_dataframe(osm_gpkg, layer=lyr)
            if len(df):
                osm_site_parts.append(df[["geometry"]])
    osm_sites = pd.concat(osm_site_parts, ignore_index=True) if osm_site_parts else gpd.GeoDataFrame(geometry=[], crs=CRS)

    def nearest_km(geom_array) -> np.ndarray:
        if not n or len(geom_array) == 0:
            return np.full(n, np.nan, dtype="float64")
        t = shapely.STRtree(np.asarray(geom_array, dtype=object))
        _, d = t.query_nearest(points, return_distance=True, all_matches=False)
        return np.round(np.asarray(d, dtype="float64") / 1000.0, 4)

    d_lio_ln = nearest_km(lio_lines.geometry.array)
    d_lio_st = nearest_km(lio_sites.geometry.array)
    d_osm_ln = nearest_km(osm_lines.geometry.array)
    d_osm_st = nearest_km(osm_sites.geometry.array)
    d_grid_ln = np.fmin(d_lio_ln, d_osm_ln)
    d_grid_st = np.fmin(d_lio_st, d_osm_st)

    add_col("nearest_hydro_lines_km", d_lio_ln, "Distance to LIO power line", "km", "Planar distance to Geospatial Ontario transmission line", provincial["hydro_lines"]["source_url"])
    add_col("nearest_hydro_sites_km", d_lio_st, "Distance to LIO electrical station", "km", "Planar distance to Geospatial Ontario station", provincial["hydro_sites"]["source_url"])
    add_col("nearest_osm_power_line_km", d_osm_ln, "Distance to OSM HV power line", "km", "Planar distance to OSM HV power line", "https://www.openstreetmap.org/copyright")
    add_col("nearest_osm_substation_km", d_osm_st, "Distance to OSM substation", "km", "Planar distance to OSM substation/power plant", "https://www.openstreetmap.org/copyright")
    add_col("nearest_grid_line_km", d_grid_ln, "Nearest grid transmission line (LIO/OSM)", "km", "Minimum planar distance to LIO or OSM transmission line", "Combined LIO + OSM")
    add_col("nearest_grid_site_km", d_grid_st, "Nearest electrical station (LIO/OSM)", "km", "Minimum planar distance to LIO or OSM substation", "Combined LIO + OSM")

    # Screening review flags union
    with rasterio.open(screening_dir / f"{tech}_reviews.tif") as ds:
        rev_bits = ds.read(1)
    rev_rows = fragment_review_flags(labels, rev_bits, n, catalog) if n else []
    del rev_bits
    for key, title, field in [
        ("screen_review_bits", "Screening review bits", "bits"),
        ("screen_review_flag_keys", "Screening review flag keys", "keys"),
        ("screen_review_flags", "Screening review flags", "labels"),
    ]:
        add_col(key, [r[field] for r in rev_rows], title, "", "Unioned public-data review flags across fragment pixels", relative(screening_dir / "Reason Catalog.json"), kind="text")

    families = {
        "resources": ["wind_mean_mps"] if tech == "wind" else ["solar_ghi_kwh_m2_day"],
        "terrain": ["slope_mean_deg"],
        "land_cover": ["lc_forest_fraction", "lc_agriculture_fraction", "lc_shrub_grass_bare_fraction"],
        "agriculture": ["soil_cli1_dominant_polygon"],
        "grid_geography": ["nearest_grid_line_km", "nearest_grid_site_km"],
    }
    for col in columns:
        col["clustering_family"] = next((f for f, ks in families.items() if col["key"] in ks), "")
        col["role"] = "clustering" if col["clustering_family"] else col["role"]
        col["missing_count"] = int(frame[col["key"]].isna().sum()) if n else 0

    meta = {
        "title": f"{study_cfg['name']} — screened {tech} candidates",
        "date": "2026-11-29",
        "technology": tech,
        "study_name": study_cfg["name"],
        "node_prefix": node_prefix,
        "crs": CRS,
        "bounds_projected": bounds,
        "width": int(round((bounds[2] - bounds[0]) / PARENT_M)),
        "height": int(round((bounds[3] - bounds[1]) / PARENT_M)),
        "cell_size_m": PARENT_M,
        "sample_size_m": SAMPLE_M,
        "parent_cell_count": len(parents),
        "node_count": n,
        "cell_count": n,
        "status_counts": counts_px,
        "screening_area_km2": {k: round(v * 0.0025, 4) for k, v in counts_px.items()},
        "candidate_area_km2": round(counts_px["potential"] * 0.0025, 4),
        "existing_siting_run": screen_run["run_id"],
        "scoring_enabled": False,
        "ranking_enabled": False,
        "fine_source_overlap_m2": {
            "lc_developed": round(float(np.nansum(frame["lc_developed_fraction"].to_numpy(dtype=float) * frame["area_km2"].to_numpy(dtype=float) * 1e6)), 2) if n else 0.0,
            "building_footprint": round(float(np.nansum(frame["building_footprint_fraction"].to_numpy(dtype=float) * frame["area_km2"].to_numpy(dtype=float) * 1e6)), 2) if n else 0.0,
            "wind_unwilling": round(float(np.nansum(frame["wind_unwilling_fraction"].to_numpy(dtype=float) * frame["area_km2"].to_numpy(dtype=float) * 1e6)), 2) if n else 0.0,
        },
    }

    rows_portable = json.loads(frame.to_json(orient="records", double_precision=12)) if n else []
    table = {"metadata": meta, "feature_groups": families, "columns": columns, "rows": rows_portable}
    write_json(folder / "location_table.json", table)
    frame.to_csv(folder / "Candidate Locations.csv", index=False, float_format="%.10g")
    pd.DataFrame(columns).to_csv(folder / "Column Dictionary.csv", index=False)
    write_json(folder / "parent_summary.json", {"metadata": meta, "rows": parents})
    pd.DataFrame(parents).to_csv(folder / "Parent Screening Audit.csv", index=False)

    # Save simplified WGS84 cells.geojson for fast viewer rendering
    cell_geoms_wgs = simplify_and_project_wgs84(geometries, tol_m=45.0, decimals=4) if n else []
    cells_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": cell_geoms_wgs[i],
                "properties": {
                    "cell_id": rows_portable[i]["cell_id"],
                    "node_id": rows_portable[i]["node_id"],
                    "parent_cell_id": rows_portable[i]["parent_cell_id"],
                    "area_km2": rows_portable[i]["area_km2"],
                    "fragment_area_km2": rows_portable[i]["fragment_area_km2"],
                },
            }
            for i in range(n)
        ],
    }
    (folder / "cells.geojson").write_text(json.dumps(cells_fc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

    print(
        f"  [{tech.upper()}] Table ready: {n:,} fragments | {meta['candidate_area_km2']:,.2f} km² | "
        f"max dev={frame['lc_developed_fraction'].max() if n else 0:.4f} | max bldg={frame['building_footprint_fraction'].max() if n else 0:.4f}",
        flush=True,
    )
    return {
        "table": table,
        "geometries_metric": geometries,
        "labels_raster": labels,
        "cells": cells_fc,
        "parents": parents,
    }


def sw_patch_hdbscan(rows: list[dict], x_feat: np.ndarray, weights: np.ndarray, components: np.ndarray, alpha: float = 0.35) -> tuple[np.ndarray, dict]:
    """Patch-coherent blended Spatial + Attribute HDBSCAN tuned cleanly for regional SW Ontario."""
    n = len(rows)
    if n == 0:
        return np.empty(0, dtype=int), {"status": "empty", "rez_count": 0, "outlier_patch_count": 0}

    unique_patches = np.unique(components)
    n_patches = len(unique_patches)
    patch_xy = np.zeros((n_patches, 2), dtype=float)
    patch_feat = np.zeros((n_patches, x_feat.shape[1]), dtype=float)
    patch_area = np.zeros(n_patches, dtype=float)

    for idx, comp_id in enumerate(unique_patches):
        members = np.flatnonzero(components == comp_id)
        w = weights[members]
        patch_area[idx] = float(w.sum())
        xy = np.asarray([[rows[m]["easting_m"], rows[m]["northing_m"]] for m in members], dtype=float) / 1000.0
        patch_xy[idx] = np.average(xy, axis=0, weights=w)
        if x_feat.shape[1]:
            patch_feat[idx] = np.average(x_feat[members], axis=0, weights=w)

    if n_patches < 4:
        node_labels = np.zeros(n, dtype=int)
        for idx, comp_id in enumerate(unique_patches):
            node_labels[components == comp_id] = idx + 1
        return node_labels, {
            "status": "small_patch_count_direct_zones",
            "alpha_attribute_weight": alpha,
            "patch_count": int(n_patches),
            "rez_count": int(n_patches),
            "outlier_patch_count": 0,
            "outlier_area_km2": 0.0,
        }

    # Memory-friendly float32 distance matrix (up to e.g. 12,000 patches = ~576 MB float32)
    d_geo = pairwise_distances(patch_xy, metric="euclidean").astype("float32")
    pos_geo = d_geo[d_geo > 0]
    s_geo = float(np.median(pos_geo)) if len(pos_geo) else 1.0
    if x_feat.shape[1]:
        d_attr = pairwise_distances(patch_feat, metric="euclidean").astype("float32")
        pos_attr = d_attr[d_attr > 0]
        s_attr = float(np.median(pos_attr)) if len(pos_attr) else 1.0
        d_blend = ((1.0 - alpha) * (d_geo / max(s_geo, 1e-9)) + alpha * (d_attr / max(s_attr, 1e-9))).astype("float64")
        del d_attr
    else:
        s_attr = None
        d_blend = (d_geo / max(s_geo, 1e-9)).astype("float64")
    del d_geo

    if n_patches >= 500:
        min_cluster_size = 50
        min_samples = 12
    elif n_patches >= 50:
        min_cluster_size = max(5, min(15, n_patches // 30))
        min_samples = max(2, min(4, min_cluster_size // 2))
    elif n_patches >= 6:
        min_cluster_size = 3
        min_samples = 2
    else:
        min_cluster_size = 2
        min_samples = 2

    raw_patch_labels = HDBSCAN(
        min_cluster_size=min_cluster_size,
        min_samples=min_samples,
        metric="precomputed",
        cluster_selection_method="eom",
    ).fit_predict(d_blend)
    del d_blend

    clustered_ids = sorted(
        [int(c) for c in np.unique(raw_patch_labels) if c >= 0],
        key=lambda c: -float(patch_area[raw_patch_labels == c].sum()),
    )
    remap = {cid: rank + 1 for rank, cid in enumerate(clustered_ids)}
    mapped_patch_labels = np.array([remap.get(int(v), 0) for v in raw_patch_labels], dtype=int)

    node_labels = np.zeros(n, dtype=int)
    for idx, comp_id in enumerate(unique_patches):
        node_labels[components == comp_id] = int(mapped_patch_labels[idx])

    return node_labels, {
        "status": "fitted",
        "alpha_attribute_weight": alpha,
        "geo_scale_median_km": round(s_geo, 4),
        "attr_scale_median": round(s_attr, 4) if s_attr is not None else None,
        "min_cluster_size": int(min_cluster_size),
        "min_samples": int(min_samples),
        "patch_count": int(n_patches),
        "rez_count": len(clustered_ids),
        "outlier_patch_count": int(np.sum(mapped_patch_labels == 0)),
        "outlier_fragment_count": int(np.sum(node_labels == 0)),
        "outlier_area_km2": round(float(patch_area[mapped_patch_labels == 0].sum()), 4),
        "clustered_area_km2": round(float(patch_area[mapped_patch_labels > 0].sum()), 4),
    }


def cluster_sw_technology(tech: str, built: dict, out_root: Path, groups: int = 12) -> tuple[dict, dict, dict]:
    folder = out_root / tech
    table = built["table"]
    rows = table["rows"]
    geometries = built["geometries_metric"]
    grid = built["labels_raster"]
    n = len(rows)

    result = {
        "metadata": {"technology": tech, "candidate_count": n, "scoring_enabled": False, "ranking_enabled": False, "illustrative_mw_per_km2": MW_PER_KM2[tech]},
        "models": {},
        "cluster_summaries": {},
        "diagnostics": {},
    }

    if n == 0:
        for m in ("geographic", "two_stage", "hdbscan"):
            result["models"][m] = {"labels": []}
            result["cluster_summaries"][m] = []
        result["diagnostics"] = {
            "geographic_group_count": 0, "feature_group_count": 0, "hdbscan_rez_count": 0,
            "hdbscan_outlier_patches": 0, "connected_component_count": 0, "largest_patch_km2": 0.0,
            "candidate_area_km2": 0.0, "est_total_capacity_mw": 0.0,
        }
        empty_fc = {"type": "FeatureCollection", "features": []}
        write_json(folder / "clustering.json", result)
        write_json(folder / "clusters.geojson", empty_fc)
        return result, {}, empty_fc

    weights = np.asarray([r["area_km2"] for r in rows], dtype=float)
    graph = graph_from_raster(grid, n)
    n_components, components = connected_components(graph, directed=False)
    x_feat, prep = weighted_features(table, weights)

    eff_groups = min(groups, max(1, n // 4)) if n >= 8 else max(1, min(groups, n))
    geographic = geographic_partition(rows, weights, eff_groups, seed=17)
    ward_labels, history = feature_partition(x_feat, weights, graph, geographic, max_subgroups=2, min_fragments=4)
    hdb_labels, hdb_info = sw_patch_hdbscan(rows, x_feat, weights, components, alpha=0.35)

    result["preprocessing"] = prep
    result["hdbscan_details"] = hdb_info
    for name, vals in [("geographic", geographic), ("two_stage", ward_labels)]:
        result["models"][name] = {"labels": vals.tolist()}
        sums = summaries(table, x_feat, weights, vals, graph, geographic)
        for s in sums:
            s["est_capacity_mw"] = round(s["area_km2"] * MW_PER_KM2[tech], 2)
            s["zone_label"] = f"{'Geographic' if name == 'geographic' else 'Ward Feature'} Group {s['cluster_id']}"
        result["cluster_summaries"][name] = sums

    result["models"]["hdbscan"] = {"labels": hdb_labels.tolist()}
    result["cluster_summaries"]["hdbscan"] = hdbscan_summaries(table, x_feat, weights, hdb_labels, graph, tech)
    result["diagnostics"] = {
        "geographic_group_count": int(len(np.unique(geographic))),
        "feature_group_count": int(len(np.unique(ward_labels))),
        "hdbscan_rez_count": int(hdb_info["rez_count"]),
        "hdbscan_outlier_patches": int(hdb_info["outlier_patch_count"]),
        "connected_component_count": int(n_components),
        "largest_patch_km2": round(float(max(weights[components == c].sum() for c in np.unique(components))), 4),
        "candidate_area_km2": round(float(weights.sum()), 4),
        "est_total_capacity_mw": round(float(weights.sum()) * MW_PER_KM2[tech], 2),
    }

    # Build dissolved simplified WGS84 cluster polygons
    cluster_geoms_metric = []
    cluster_props = []
    for model_id, vals in [("geographic", geographic), ("two_stage", ward_labels), ("hdbscan", hdb_labels)]:
        for summary in result["cluster_summaries"][model_id]:
            ix = np.flatnonzero(vals == summary["cluster_id"])
            cluster_geoms_metric.append(shapely.union_all(geometries[ix]))
            cluster_props.append(dict(summary, technology=tech, model_id=model_id))

    cluster_geoms_wgs = simplify_and_project_wgs84(cluster_geoms_metric, tol_m=50.0, decimals=4)
    zones_fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": cluster_geoms_wgs[i], "properties": cluster_props[i]}
            for i in range(len(cluster_props))
        ],
    }

    write_json(folder / "clustering.json", result)
    (folder / "clusters.geojson").write_text(json.dumps(zones_fc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

    # Export CSVs
    keys = ["geographic_group_id", "ward_feature_group_id", "hdbscan_rez_id"] + [c["key"] for c in table["columns"]]
    with (folder / "Location Clusters.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        writer.writeheader()
        for i, row in enumerate(rows):
            hdb_val = result["models"]["hdbscan"]["labels"][i]
            writer.writerow(dict(
                row,
                geographic_group_id=result["models"]["geographic"]["labels"][i],
                ward_feature_group_id=result["models"]["two_stage"]["labels"][i],
                hdbscan_rez_id="OUTLIER" if hdb_val == 0 else hdb_val,
            ))

    sum_fields = [
        "stage", "cluster_id", "zone_label", "geographic_group_id",
        "node_count", "n_components", "area_km2", "est_capacity_mw", "representative_cell_id",
    ]
    with (folder / "Cluster Summary.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=sum_fields)
        writer.writeheader()
        for stage, slist in result["cluster_summaries"].items():
            for s in slist:
                writer.writerow({k: stage if k == "stage" else s.get(k) for k in sum_fields})

    # Compute HDBSCAN cluster geometries (or standalone connected patches) for Shared Grid Corridors
    hdb_geom_map = {}
    for s in result["cluster_summaries"]["hdbscan"]:
        cid = int(s["cluster_id"])
        if cid > 0:
            ix = np.flatnonzero(hdb_labels == cid)
            hdb_geom_map[f"REZ-{cid}"] = (shapely.union_all(geometries[ix]), s)
    if not hdb_geom_map and n > 0:
        comp_areas = []
        for comp_id in np.unique(components):
            ix = np.flatnonzero(components == comp_id)
            comp_areas.append((float(weights[ix].sum()), comp_id, ix))
        comp_areas.sort(key=lambda t: -t[0])
        for idx, (area_val, _comp_id, ix) in enumerate(comp_areas, start=1):
            w_sub = weights[ix]
            muni_areas: dict[str, float] = {}
            for pos in ix:
                m_name = str(rows[pos].get("municipality") or "")
                muni_areas[m_name] = muni_areas.get(m_name, 0.0) + float(weights[pos])
            dom_muni = max(muni_areas.items(), key=lambda kv: kv[1])[0] if muni_areas else ""
            g_vals = np.array([rows[pos].get("nearest_grid_site_km") for pos in ix], dtype=float)
            ok = np.isfinite(g_vals)
            mean_gs = float(np.average(g_vals[ok], weights=w_sub[ok])) if ok.any() else 0.0
            patch_summary = {
                "zone_label": f"Standalone {tech.title()} Patch {idx} ({dom_muni})",
                "municipality": dom_muni,
                "area_km2": area_val,
                "est_capacity_mw": round(area_val * MW_PER_KM2[tech], 2),
                "means": {"nearest_grid_site_km": round(mean_gs, 4)},
            }
            hdb_geom_map[f"PATCH-{idx}"] = (shapely.union_all(geometries[ix]), patch_summary)

    return result, hdb_geom_map, zones_fc


def export_county_and_shared_grid(out_root: Path, results_by_tech: dict, hdb_geoms_by_tech: dict) -> dict:
    """Export regional County Summary.csv and Shared Grid Corridors.csv (<=15 km Wind+Solar co-location proximity)."""
    county_rows = []
    for tech in ("wind", "solar"):
        table = results_by_tech[tech]["table"]
        clustering = results_by_tech[tech]["clustering"]
        rows = table["rows"]
        if not rows:
            continue
        df = pd.DataFrame(rows)
        df["hdbscan_rez_id"] = clustering["models"]["hdbscan"]["labels"]
        df["est_mw"] = df["area_km2"] * MW_PER_KM2[tech]
        res_col = "wind_mean_mps" if tech == "wind" else "solar_ghi_kwh_m2_day"
        def safe_wmean(series: pd.Series, w: np.ndarray, digits: int) -> float | None:
            arr = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
            ok = np.isfinite(arr)
            return round(float(np.average(arr[ok], weights=w[ok])), digits) if ok.any() else None

        for (upper, muni), grp in df.groupby(["upper_tier_municipality", "municipality"], sort=True):
            w = grp["area_km2"].to_numpy(dtype=float)
            rez_ids = sorted({int(x) for x in grp["hdbscan_rez_id"] if int(x) > 0})
            county_rows.append({
                "technology": tech,
                "upper_tier_region": upper,
                "municipality": muni,
                "fragment_count": int(len(grp)),
                "viable_km2": round(float(w.sum()), 3),
                "est_capacity_mw": round(float(grp["est_mw"].sum()), 1),
                "mean_resource": safe_wmean(grp[res_col], w, 3),
                "mean_grid_line_km": safe_wmean(grp["nearest_grid_line_km"], w, 2),
                "mean_grid_site_km": safe_wmean(grp["nearest_grid_site_km"], w, 2),
                "hdbscan_rez_ids": ";".join(map(str, rez_ids)) if rez_ids else "OUTLIER_ONLY",
            })
    county_df = pd.DataFrame(county_rows)
    if len(county_df):
        county_df = county_df.sort_values(["technology", "viable_km2"], ascending=[True, False])
    county_df.to_csv(out_root / "County Summary.csv", index=False)

    # Shared Grid Corridors: Wind zones (clustered REZs or standalone patches) & Solar HDBSCAN REZs within 15 km
    shared_cols = [
        "wind_zone",
        "wind_municipality",
        "solar_hdbscan_rez",
        "separation_km",
        "wind_area_km2",
        "wind_est_mw",
        "solar_area_km2",
        "solar_est_mw",
        "wind_nearest_grid_site_km",
        "solar_nearest_grid_site_km",
    ]
    shared_rows = []
    wind_map = hdb_geoms_by_tech.get("wind", {})
    solar_map = hdb_geoms_by_tech.get("solar", {})
    solar_rezs = [(s_key, val) for s_key, val in sorted(solar_map.items()) if str(s_key).startswith("REZ-")]
    if not solar_rezs:
        solar_rezs = list(sorted(solar_map.items()))
    for w_key, (w_geom, w_sum) in sorted(wind_map.items()):
        for s_key, (s_geom, s_sum) in solar_rezs:
            dist_km = float(w_geom.distance(s_geom)) / 1000.0
            if dist_km <= 15.0:
                shared_rows.append({
                    "wind_zone": str(w_sum.get("zone_label") or w_key),
                    "wind_municipality": str(w_sum.get("municipality") or ""),
                    "solar_hdbscan_rez": str(s_sum.get("zone_label") or s_key),
                    "separation_km": round(dist_km, 2),
                    "wind_area_km2": round(float(w_sum["area_km2"]), 2),
                    "wind_est_mw": round(float(w_sum["est_capacity_mw"]), 1),
                    "solar_area_km2": round(float(s_sum["area_km2"]), 2),
                    "solar_est_mw": round(float(s_sum["est_capacity_mw"]), 1),
                    "wind_nearest_grid_site_km": round(float((w_sum.get("means") or {}).get("nearest_grid_site_km") or 0.0), 2),
                    "solar_nearest_grid_site_km": round(float((s_sum.get("means") or {}).get("nearest_grid_site_km") or 0.0), 2),
                })
    shared_df = pd.DataFrame(shared_rows, columns=shared_cols)
    if len(shared_df):
        shared_df = shared_df.sort_values("separation_km")
    shared_df.to_csv(out_root / "Shared Grid Corridors.csv", index=False)
    print(f"[SW Summary] County rows: {len(county_df)} | Shared Wind+Solar grid pairs (<=15 km): {len(shared_df)}", flush=True)
    return {"county_rows": len(county_df), "shared_corridor_pairs": len(shared_df)}


def sw_screening_images(tif_path: Path, max_dim: int = 2000) -> dict:
    """Warp SW 50 m screening raster cleanly to EPSG:3857 capped at max_dim px for compact HTML."""
    with rasterio.open(tif_path) as ds:
        dst_transform, dst_width, dst_height = calculate_default_transform(ds.crs, "EPSG:3857", ds.width, ds.height, *ds.bounds)
        m = max(dst_width, dst_height)
        if m > max_dim:
            scale = m / float(max_dim)
            new_w = max(1, int(round(dst_width / scale)))
            new_h = max(1, int(round(dst_height / scale)))
            dst_transform = dst_transform * Affine.scale(dst_width / new_w, dst_height / new_h)
            dst_width, dst_height = new_w, new_h
        screen = np.zeros((dst_height, dst_width), dtype="uint8")
        reproject(
            rasterio.band(ds, 1), screen, src_transform=ds.transform, src_crs=ds.crs,
            dst_transform=dst_transform, dst_crs="EPSG:3857", src_nodata=0, dst_nodata=0, resampling=Resampling.nearest,
        )
    west, south, east, north = array_bounds(dst_height, dst_width, dst_transform)
    lon, lat = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True).transform([west, east], [south, north])
    images = {}
    for name, show_cand in [("all", True), ("restrictions", False)]:
        rgba = np.zeros((*screen.shape, 4), dtype="uint8")
        rgba[:, :, :3] = STATUS_RGB[np.where(screen <= 3, screen, 0)]
        rgba[:, :, 3] = np.where((screen > 0) & ((screen != 3) | show_cand), 205, 0)
        buf = BytesIO()
        Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG", optimize=True)
        images[name] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    return {"bounds": [[float(lat[0]), float(lon[0])], [float(lat[1]), float(lon[1])]], "images": images}


def make_sw_comparison_figure(out_root: Path, screening_dir: Path, payload: dict) -> Path:
    """Create 2x3 regional figure (Wind + Solar x Screening / Connected Ward / HDBSCAN)."""
    study_cfg = read_json(screening_dir / "Study Config.json")
    with TemporaryDirectory(prefix="rez-sw-fig-") as tmpdir:
        os.environ["MPLCONFIGDIR"] = tmpdir
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.colors import ListedColormap
        from matplotlib.patches import Patch

        fig, axes = plt.subplots(2, 3, figsize=(18, 12.5), facecolor="#f5f8fa")
        for r_idx, tech in enumerate(("wind", "solar")):
            d = payload[tech]
            bounds = d["table"]["metadata"]["bounds_projected"]
            extent = [bounds[0] / 1000, bounds[2] / 1000, bounds[1] / 1000, bounds[3] / 1000]
            with rasterio.open(out_root / tech / "status.tif") as ds:
                status = ds.read(1, out_shape=(ds.height // 2, ds.width // 2), resampling=Resampling.nearest)
            with rasterio.open(out_root / tech / "node_labels.tif") as ds:
                nodes = ds.read(1, out_shape=(ds.height // 2, ds.width // 2), resampling=Resampling.nearest)

            km2 = d["table"]["metadata"]["candidate_area_km2"]
            n_comp = d["clustering"]["diagnostics"]["connected_component_count"]

            # Col 0: Screening
            ax0 = axes[r_idx, 0]
            ax0.imshow(status, cmap=ListedColormap(["white", "#c54d4c", "#e1a937", "#1b8a5a"]), vmin=0, vmax=3, extent=extent, interpolation="nearest")
            min_ha = study_cfg["osm_rules"][f"min_patch_{tech}_ha"]
            ax0.set_title(f"{tech.title()} · 50 m OSM + Clearances\n{km2:,.1f} km² viable across {n_comp:,} patches (≥{min_ha:g} ha)", fontsize=11, fontweight="bold", color="#123c5c")
            ax0.set_ylabel("Northing (km, EPSG:26917)", fontsize=9.5)

            for c_idx, (stage, stage_title) in enumerate([("two_stage", "Connected Ward"), ("hdbscan", "HDBSCAN REZ Zones")], start=1):
                ax = axes[r_idx, c_idx]
                ax.imshow(np.where(status == 3, 0, status), cmap=ListedColormap(["white", "#ead3d2", "#f2e3bd"]), vmin=0, vmax=2, extent=extent, interpolation="nearest")
                labels = d["clustering"]["models"][stage]["labels"]
                if labels:
                    lookup = np.asarray([0, *labels], dtype="int32")
                    labelled = lookup[nodes]
                    if stage == "hdbscan":
                        out_m = (nodes > 0) & (labelled == 0)
                        if out_m.any():
                            ax.imshow(np.ma.masked_where(~out_m, np.zeros_like(nodes)), cmap=ListedColormap(["#6c7a86"]), extent=extent, interpolation="nearest")
                        cl_m = (nodes > 0) & (labelled > 0)
                        if cl_m.any():
                            ax.imshow(np.ma.masked_where(~cl_m, (labelled - 1) % len(COLORS)), cmap=ListedColormap(COLORS), vmin=0, vmax=len(COLORS) - 1, extent=extent, interpolation="nearest")
                        n_rez = d["clustering"]["diagnostics"]["hdbscan_rez_count"]
                        n_out = d["clustering"]["diagnostics"]["hdbscan_outlier_patches"]
                        ax.set_title(f"{tech.title()} · {stage_title}\n{n_rez} REZ zones + {n_out} outlier patches", fontsize=11, fontweight="bold", color="#123c5c")
                    else:
                        ax.imshow(np.ma.masked_where(nodes == 0, (labelled - 1) % len(COLORS)), cmap=ListedColormap(COLORS), vmin=0, vmax=len(COLORS) - 1, extent=extent, interpolation="nearest")
                        n_grp = d["clustering"]["diagnostics"]["feature_group_count"]
                        ax.set_title(f"{tech.title()} · {stage_title}\n{n_grp:,} connected feature groups", fontsize=11, fontweight="bold", color="#123c5c")
                ax.set_xlabel("Easting (km, EPSG:26917)", fontsize=9.5)

            ax0.set_xlabel("Easting (km, EPSG:26917)", fontsize=9.5)
            for ax in axes[r_idx]:
                ax.tick_params(labelsize=8.5)

        wind_bldg_m = study_cfg["osm_rules"]["wind_building_setback_m"]
        region_head = str(study_cfg["name"]).split("·")[0].strip()
        land_km2_hdr = round(float(study_cfg.get("land_area_km2", 0.0)))
        fig_title = (
            f"{study_cfg['name']} — Screening, Connected Ward & HDBSCAN REZs"
            if wind_bldg_m == 0
            else f"{region_head} ({land_km2_hdr:,} km²) — Hybrid OSM + Official Screening, Connected Ward & HDBSCAN REZs"
        )
        fig.suptitle(fig_title, fontsize=16.5, fontweight="bold", color="#123c5c", y=0.97)
        fig.legend(
            handles=[
                Patch(color="#c54d4c", label="Excluded (OSM landuse, bldg clearances, roads/rail, water, wetlands, forest, Prime Ag/WCO)"),
                Patch(color="#e1a937", label="Filtered sliver (< 5 ha Solar / < 25 ha Wind)"),
                Patch(color="#1b8a5a", label="Viable REZ candidate land"),
                Patch(color="#6c7a86", label="HDBSCAN standalone outlier patch"),
            ],
            loc="lower center", bbox_to_anchor=(0.5, 0.02), ncol=2, frameon=False, fontsize=10,
        )
        fig.subplots_adjust(left=0.05, right=0.98, top=0.89, bottom=0.11, hspace=0.25, wspace=0.15)
        out_png = out_root / "Screened Clustering Comparison.png"
        fig.savefig(out_png, dpi=150, facecolor=fig.get_facecolor())
        plt.close(fig)
        return out_png


SW_VIEWER_SCRIPT = r"""
const P=__PAYLOAD__;
const viewer=map_rez_screened;
const technology=document.getElementById('technology'), stage=document.getElementById('stage'), groups=document.getElementById('groups');
const geographicFilter=document.getElementById('geographic-filter');
const restrictionControl=document.getElementById('restrictions');
const esc=v=>String(v??'Not reported').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number=(v,d=3)=>Number(v).toLocaleString(undefined,{maximumFractionDigits:d});
const colour=id=>Number(id)===0?'#60707c':P.colors[(Number(id)-1)%P.colors.length];
const active=()=>P.technologies[technology.value];
const model=()=>stage.value==='screening'?'hdbscan':stage.value;
let statusLayer,parentLayer,fragmentLayer,zoneLayer,highlightLayer;
const initial=P.technologies.solar.screening.bounds;
const fullBounds=L.latLngBounds(initial);
viewer.fitBounds(fullBounds,{padding:[16,16]});
L.control.zoom({position:'bottomright'}).addTo(viewer);
viewer.createPane('screening');viewer.getPane('screening').style.zIndex=390;
viewer.createPane('fragments');viewer.getPane('fragments').style.zIndex=410;
viewer.createPane('highlights');viewer.getPane('highlights').style.zIndex=450;
function clear(layer){if(layer)viewer.removeLayer(layer);return null;}
function show(title,body){document.getElementById('selection-title').textContent=title;document.getElementById('selection').innerHTML=body;}
function value(key,v){if(v===null||v===undefined||v==='')return 'Not reported';if(typeof v==='number'){if(key.endsWith('_fraction'))return number(v*100,2)+'%';return number(v,key==='longitude'||key==='latitude'?5:3);}return esc(v);}
function tableOf(obj,keys){const defs=Object.fromEntries(active().table.columns.map(c=>[c.key,c])), fitted=new Set(Object.values(active().table.feature_groups).flat());return '<table>'+keys.filter(k=>k in obj).map(k=>'<tr><td>'+esc(defs[k]?.label||k.replaceAll('_',' '))+(defs[k]?.unit?'<br><span class="muted">'+esc(defs[k].unit)+'</span>':'')+(fitted.has(k)?'<br><span class="muted">Used for feature grouping</span>':'')+'</td><td>'+value(k,obj[k])+'</td></tr>').join('')+'</table>';}
function makeHighlight(feature){highlightLayer=clear(highlightLayer);if(feature)highlightLayer=L.geoJSON(feature,{pane:'highlights',interactive:false,style:{color:'#112f43',weight:3,fillOpacity:0}}).addTo(viewer);}
function showParent(p){groups.value='';makeHighlight(null);show(p.cell_id+' · 5 km tile','<p>5 km × 5 km Southwestern Ontario parent audit tile.</p><table><tr><td>Hard Excluded</td><td>'+number(p.excluded_fraction*100,2)+'%</td></tr><tr><td>Sub-threshold sliver (&lt; min ha)</td><td>'+number(p.uncertain_fraction*100,2)+'%</td></tr><tr><td>Viable REZ Candidate</td><td>'+number(p.potential_fraction*100,2)+'%</td></tr><tr><td>Retained area</td><td>'+number(p.potential_area_km2,4)+' km²</td></tr><tr><td>Retained fragments</td><td>'+number(p.node_count,0)+'</td></tr></table>');}
function showNode(index){const d=active(),r=d.table.rows[index];if(!r)return;const geo=d.clustering.models.geographic?.labels[index], ward=d.clustering.models.two_stage?.labels[index], hdb=d.clustering.models.hdbscan?.labels[index];const hdbTxt=hdb===0?'Standalone Outlier (Unclustered)':'REZ '+hdb;makeHighlight(d.cells.features[index]);let body='<p class="selected-note"><strong>HDBSCAN:</strong> '+esc(hdbTxt)+'<br><strong>Connected Ward:</strong> Group '+esc(ward)+' (Geo '+esc(geo)+')</p><p><strong>'+number(r.area_km2,4)+' km²</strong> ('+number(r.area_km2*100,2)+' ha) retained in '+esc(r.parent_cell_id)+' ('+esc(r.municipality)+', '+esc(r.upper_tier_municipality)+').</p>';
const keys=['municipality','upper_tier_municipality','wind_host_record','wind_mean_mps','solar_ghi_kwh_m2_day','slope_mean_deg','lc_agriculture_fraction','lc_shrub_grass_bare_fraction','lc_developed_fraction','building_footprint_fraction','soil_cli1_dominant_polygon','nearest_grid_site_km','nearest_grid_line_km','nearest_osm_substation_km','nearest_hydro_sites_km'];body+=tableOf(r,keys)+'<details><summary>All retained attributes</summary>'+tableOf(r,d.table.columns.map(c=>c.key))+'</details>';show(r.cell_id,body);}
function groupSummaries(){return active().clustering.cluster_summaries?.[model()]||[];}
function populateGroups(){let summaries=groupSummaries();if(stage.value==='two_stage'&&geographicFilter.value)summaries=summaries.filter(s=>Number(s.geographic_group_id)===Number(geographicFilter.value));groups.innerHTML='<option value="">Choose a zone / group to zoom & inspect</option>'+summaries.map(s=>'<option value="'+s.cluster_id+'">'+esc(s.zone_label||('Group '+s.cluster_id))+' · '+number(s.area_km2,2)+' km² (~'+number(s.est_capacity_mw,1)+' MW)</option>').join('');groups.disabled=!summaries.length;}
function showGroup(id,zoom=true){const d=active(),s=groupSummaries().find(s=>Number(s.cluster_id)===Number(id));if(!s)return;const f=d.zones.features.find(f=>f.properties.model_id===model()&&Number(f.properties.cluster_id)===Number(id));makeHighlight(f);if(f&&zoom)viewer.fitBounds(L.geoJSON(f).getBounds(),{padding:[35,35],maxZoom:13});let body='<p><i class="swatch" style="background:'+colour(id)+'"></i> <strong>'+number(s.area_km2,3)+' km²</strong> ('+number(s.area_km2*100,1)+' ha) · <strong>~'+number(s.est_capacity_mw,1)+' MW</strong> illustrative nameplate</p><p>'+number(s.n_components,0)+' contiguous patch'+(s.n_components===1?'':'es')+' ('+number(s.node_count,0)+' grid fragments).</p>';
body+=tableOf(s.means||{},['wind_mean_mps','solar_ghi_kwh_m2_day','slope_mean_deg','lc_agriculture_fraction','lc_shrub_grass_bare_fraction','nearest_grid_line_km','nearest_grid_site_km']);show(s.zone_label||('Group '+id),body);}
function redraw(){const d=active();statusLayer=clear(statusLayer);parentLayer=clear(parentLayer);fragmentLayer=clear(fragmentLayer);zoneLayer=clear(zoneLayer);highlightLayer=clear(highlightLayer);
const isScreen=stage.value==='screening',labels=d.clustering.models[model()]?.labels||[];restrictionControl.disabled=isScreen;
if(isScreen||restrictionControl.checked)statusLayer=L.imageOverlay(d.screening.images[isScreen?'all':'restrictions'],d.screening.bounds,{pane:'screening',opacity:isScreen?.78:.44,interactive:false}).addTo(viewer);
parentLayer=L.geoJSON(d.parents,{style:{color:'#000',weight:0,opacity:0,fillOpacity:0},onEachFeature:(f,l)=>{l.on('click',e=>{L.DomEvent.stopPropagation(e);showParent(f.properties);});}}).addTo(viewer);
fragmentLayer=L.geoJSON(d.cells,{pane:'fragments',style:f=>{const i=d.index[f.properties.cell_id],lbl=labels[i];const isOut=(stage.value==='hdbscan'&&lbl===0);return {color:isScreen?'#155d3e':isOut?'#4e5d68':'#20384c',weight:isScreen?.4:.55,dashArray:isOut?'4,3':null,opacity:.75,fillColor:isScreen?'#1b8a5a':colour(lbl),fillOpacity:isScreen?.28:isOut?.38:.68};},onEachFeature:(f,l)=>{const i=d.index[f.properties.cell_id],r=d.table.rows[i],lbl=labels[i];const tag=stage.value==='hdbscan'?(lbl===0?'Outlier patch':'HDBSCAN REZ '+lbl):('Group '+lbl);l.bindTooltip(esc(r.cell_id)+' ('+esc(r.municipality)+')<br>'+number(r.area_km2*100,1)+' ha'+(isScreen?'':' · '+esc(tag)),{sticky:true,direction:'top'});l.on('click',e=>{L.DomEvent.stopPropagation(e);showNode(i);});}}).addTo(viewer);
if(!isScreen)zoneLayer=L.geoJSON({type:'FeatureCollection',features:d.zones.features.filter(f=>f.properties.model_id===stage.value)},{pane:'highlights',interactive:false,style:f=>({color:f.properties.cluster_id===0?'#596873':'#163247',weight:f.properties.cluster_id===0?1.1:1.6,dashArray:f.properties.cluster_id===0?'5,4':null,opacity:.9,fill:false})}).addTo(viewer);
const areas=d.table.metadata.screening_area_km2,diag=d.clustering.diagnostics;
const geographicSummaries=d.clustering.cluster_summaries?.geographic||[];geographicFilter.innerHTML='<option value="">All geographic groups</option>'+geographicSummaries.map(s=>'<option value="'+s.cluster_id+'">Geographic group '+s.cluster_id+' · '+number(s.area_km2,2)+' km²</option>').join('');document.getElementById('geographic-filter-control').hidden=stage.value!=='two_stage';populateGroups();document.getElementById('group-control').hidden=isScreen;
let statExtra='';
if(isScreen)statExtra='<p class="muted">Hard excluded: '+number(areas.excluded,1)+' km² · Filtered slivers (&lt; min ha): '+number(areas.uncertain,1)+' km².</p>';
else if(stage.value==='hdbscan')statExtra='<p><strong>'+diag.hdbscan_rez_count+' HDBSCAN REZ zones</strong> + '+diag.hdbscan_outlier_patches+' standalone outlier patches · <strong>~'+number(diag.est_total_capacity_mw,0)+' MW</strong> illustrative candidate potential.</p>';
else statExtra='<p><strong>'+groupSummaries().length+' '+(stage.value==='geographic'?'geographic':'Connected Ward')+' groups</strong> · <strong>~'+number(diag.est_total_capacity_mw,0)+' MW</strong> illustrative candidate potential.</p>';
document.getElementById('model-stats').innerHTML='<div class="metrics"><div class="metric"><strong>'+number(areas.potential,1)+'</strong>viable km²</div><div class="metric"><strong>'+number(diag.connected_component_count,0)+'</strong>clean patches</div></div>'+statExtra;
const captions={screening:'50 m OSM occupied landuse + AAFC developed + ODB/LIO/OSM building clearances + ORN/OSM road/rail + official env/ag/WCO rules.',geographic:'Stage 1: Area-weighted K-means on projected coordinates across Southwestern Ontario.',two_stage:'Connected Spatial Ward: splits/merges strictly within contiguous patches across 5 balanced feature families.',hdbscan:'HDBSCAN (blended distance α=0.35): groups nearby regional corridors with matching attributes into REZs and marks lone patches as outliers.'};
document.getElementById('stage-caption').textContent=captions[stage.value];
document.getElementById('legend-items').innerHTML='<span class="legend-item"><i class="swatch" style="background:#c54d4c"></i>Excluded (OSM + buffers + rules)</span><span class="legend-item"><i class="swatch" style="background:#e1a937"></i>Filtered sliver (&lt; min ha)</span>'+(isScreen?'<span class="legend-item"><i class="swatch" style="background:#1b8a5a"></i>Viable REZ land</span>':stage.value==='hdbscan'?'<span class="legend-item"><i class="swatch" style="background:linear-gradient(90deg,#3275b5,#bd6638,#7752a8)"></i>HDBSCAN REZ Zones</span><span class="legend-item"><i class="swatch" style="background:#60707c"></i>Standalone Outlier Patch</span>':'<span class="legend-item"><i class="swatch" style="background:linear-gradient(90deg,#3275b5,#bd6638,#7752a8)"></i>Cluster Groups</span>');
document.getElementById('technology-files').innerHTML=d.links.map(l=>'<a href="'+esc(l.href)+'">'+esc(l.title)+'</a>').join('');
if(!d.table.rows.length)show('No viable patches ≥ threshold','<div class="empty"><strong>0 patches survive clearances for '+technology.options[technology.selectedIndex].text+'.</strong></div>');
else show('Click any REZ patch or choose a zone above','<p>Switch basemaps (top-right → <strong>Google Satellite</strong> or <strong>OpenStreetMap</strong>) to inspect Southwestern Ontario wind &amp; solar pockets on the ground.</p>');
}
for(const d of Object.values(P.technologies)){d.index=Object.fromEntries(d.table.rows.map((r,i)=>[r.cell_id,i]));}
technology.onchange=redraw;stage.onchange=redraw;restrictionControl.onchange=redraw;geographicFilter.onchange=populateGroups;groups.onchange=()=>{if(groups.value!=='')showGroup(Number(groups.value));};document.getElementById('reset').onclick=()=>viewer.fitBounds(fullBounds,{padding:[16,16]});
viewer.on('baselayerchange',e=>{document.getElementById('google-brand').style.display=e.name==='Google Satellite'?'block':'none';});
redraw();
"""


def build_sw_viewer(out_root: Path, screening_dir: Path, payload: dict) -> Path:
    study_cfg = read_json(screening_dir / "Study Config.json")
    rules = study_cfg["osm_rules"]
    bounds = study_cfg["bounds"]
    centre_lon, centre_lat = Transformer.from_crs(study_cfg["crs"], 4326, always_xy=True).transform(
        (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
    )

    m = folium.Map(location=[centre_lat, centre_lon], zoom_start=8, tiles=None, prefer_canvas=True, zoom_control=False)
    m._id = "rez_screened"
    m.default_js = []
    m.default_css = []
    figure = m.get_root()
    figure._id = "rez_screened_figure"

    from build_map import data_url  # noqa: E402
    leaflet_css = re.sub(
        r"""url\((["']?)(images/[^)"']+)\1\)""",
        lambda match: "url(" + data_url("assets/vendor/" + match.group(2)) + ")",
        (ROOT / "assets/vendor/leaflet.css").read_text(),
    )
    figure.header.add_child(Element("<style>" + leaflet_css + "</style>"))
    figure.header.add_child(Element("<script>" + (ROOT / "assets/vendor/leaflet.js").read_text().split("//# sourceMappingURL=")[0] + "</script>"))

    for idx, base in enumerate(json.loads((ROOT / "data/basemaps.json").read_text())):
        url = base["template"]
        if base.get("provider") == "carto":
            url += "?key=" + carto_browser_key()
        tile = folium.TileLayer(
            tiles=url, name=base["title"], attr=base["credit"],
            max_native_zoom=base.get("maxNativeZoom", 19), max_zoom=19,
            show=bool(base.get("default")), overlay=False,
        )
        tile._id = f"screened_base_{idx}"
        tile.add_to(m)

    control = folium.LayerControl(position="topright", collapsed=True)
    control._id = "screened_basemaps"
    control.add_to(m)
    figure.header.add_child(Element(f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{escape(study_cfg['name'])} — REZ Viewer</title><style>{CSS}</style>"))

    wind_no_550 = rules["wind_building_setback_m"] == 0
    region_head = str(study_cfg["name"]).split("·")[0].strip()
    munis_cnt = int(study_cfg.get("municipalities_count", 0))
    land_km2_hdr = float(study_cfg.get("land_area_km2", 0.0))
    is_shield = study_cfg.get("node_prefix") == "CS"
    scope_desc = (
        f"{munis_cnt} Municipalities + Unorganized Shield ({land_km2_hdr:,.0f} km² land)"
        if is_shield
        else f"16 Regions / {munis_cnt} Municipalities ({land_km2_hdr:,.0f} km² land)"
    )
    notice_txt = (
        f"<strong>Sensitivity scenario ({escape(region_head)}): Wind 550 m building setback removed.</strong> Wind retains physical 0 m ODB/LIO/OSM building footprint exclusions alongside WCO municipalities, roads/rail, CLI 1–3, and environmental rules. O. Reg. 359/09 non-participating noise-receptor checks still apply at site level."
        if wind_no_550
        else f"<strong>{escape(region_head)} regional screen.</strong> Combines Geofabrik Ontario OpenStreetMap, StatCan 2021 Pop Centres &amp; ODB v3 buildings, AAFC 2025 crop/developed cover, ORN roads, OMAFA CLI soils, GGH prime agriculture (where covered), and Sept 2025 WCO wind host records."
    )
    solar_sel = "" if wind_no_550 else " selected"
    wind_sel = " selected" if wind_no_550 else ""

    html = f"""<header><h1>REZ Screening &amp; Clustering · {escape(study_cfg['name'])}</h1><p>{scope_desc} · Solar ≥{rules['min_patch_solar_ha']:g} ha ({rules['solar_building_clearance_m']:g}m bldg) · Wind ≥{rules['min_patch_wind_ha']:g} ha ({rules['wind_building_setback_m']:g}m bldg) · Connected Ward vs. HDBSCAN</p></header>
<aside>
<div class="notice">{notice_txt} <a href="County%20Summary.csv">County Summary CSV</a> · <a href="Shared%20Grid%20Corridors.csv">Shared Grid Corridors CSV</a></div>
<label for="technology">Technology</label>
<select id="technology">
  <option value="solar"{solar_sel}>Ground-mounted solar (≥ {rules['min_patch_solar_ha']:g} ha, {rules['solar_building_clearance_m']:g} m bldg)</option>
  <option value="wind"{wind_sel}>Onshore wind (≥ {rules['min_patch_wind_ha']:g} ha, {rules['wind_building_setback_m']:g} m bldg)</option>
</select>
<label for="stage">Clustering / View Stage</label>
<select id="stage">
  <option value="screening">1 · Screening categories (OSM + Clearances)</option>
  <option value="geographic">2 · Geographic groups (Coordinate K-Means)</option>
  <option value="two_stage">3 · Connected Ward (Within-Patch Sub-Zones)</option>
  <option value="hdbscan" selected>4 · HDBSCAN REZ Zones (+ Isolated Outliers)</option>
</select>
<p id="stage-caption" class="muted stage-caption"></p>
<div id="model-stats"></div>
<div id="group-control">
  <div id="geographic-filter-control" hidden>
    <label for="geographic-filter">Filter by geographic group</label>
    <select id="geographic-filter"></select>
  </div>
  <label for="groups">Inspect a Zone / Group</label>
  <select id="groups"></select>
</div>
<label class="checklabel"><input id="restrictions" type="checkbox" checked> Show excluded &amp; filtered-sliver backdrop</label>
<div class="action-row"><button id="reset">Zoom to {escape(region_head)}</button></div>
<h2 id="selection-title">Inspect a location</h2>
<div id="selection"></div>
<h2>Downloads &amp; Summary Figure</h2>
<div id="technology-files" class="links"></div>
<div class="links"><a href="Screened%20Clustering%20Comparison.png">Open 6-panel Wind &amp; Solar Screening + Ward vs. HDBSCAN figure</a></div>
<a class="image-link" href="Screened%20Clustering%20Comparison.png"><img src="Screened%20Clustering%20Comparison.png" alt="Southwestern Ontario Screening, Ward, and HDBSCAN"></a>
</aside>
<details id="legend" class="legend" open><summary>Legend · collapse</summary><div id="legend-items" class="legend-items"></div></details>"""

    google_logo = base64.b64encode((ROOT / "assets/vendor/google-maps-logo.png").read_bytes()).decode("ascii")
    html += '<div id="google-brand"><img alt="Google Maps" src="data:image/png;base64,' + google_logo + '"></div>'
    figure.html.add_child(Element(html))

    # Strip verbose screening-flag strings & trim float precision strictly in embedded JS payload
    omit_viewer_keys = {"screen_review_bits", "screen_review_flag_keys", "screen_review_flags"}
    viewer_payload = {}
    for tech in ("wind", "solar"):
        d = payload[tech]
        raw_table = d["table"]
        slim_cols = [c for c in raw_table["columns"] if c["key"] not in omit_viewer_keys]
        slim_rows = []
        for r in raw_table["rows"]:
            sr = {}
            for k, v in r.items():
                if k in omit_viewer_keys:
                    continue
                if isinstance(v, float):
                    sr[k] = round(v, 5 if k in {"longitude", "latitude"} else 4)
                else:
                    sr[k] = v
            slim_rows.append(sr)
        slim_table = {
            "metadata": raw_table["metadata"],
            "feature_groups": raw_table["feature_groups"],
            "columns": slim_cols,
            "rows": slim_rows,
        }
        viewer_payload[tech] = {
            "table": slim_table,
            "cells": d["cells"],
            "clustering": d["clustering"],
            "zones": d["zones"],
            "parents": d["parents_fc"],
            "screening": d["screening"],
            "links": d["links"],
        }

    json_str = json.dumps({"technologies": viewer_payload, "colors": COLORS}, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    page = figure.render().replace("</html>", "<script>" + SW_VIEWER_SCRIPT.replace("__PAYLOAD__", json_str) + "</script>\n</html>")
    dest = out_root / "REZ Screened Clustering.html"
    dest.write_text(page, encoding="utf-8")
    return dest


def run_pipeline(screening_run: Path, output_dir: Path, geographic_groups: int = 12) -> dict:
    screening_run = screening_run.resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"Output folder already exists: {output_dir}")
    before_map = check_map_unchanged()

    study_cfg = read_json(screening_run / "Study Config.json")
    sw_manifest = read_json(owned(study_cfg["sw_manifest"]))
    rasters = read_json(owned("data/screening/manifests/rasters.json"))["layers"]
    provincial = read_json(owned("data/screening/manifests/provincial_sources.json"))["layers"]

    output_dir.mkdir(parents=True)
    payload: dict[str, dict] = {}
    hdb_geoms: dict[str, dict] = {}
    summary: dict[str, dict] = {}

    for tech in ("wind", "solar"):
        built = build_sw_technology(tech, screening_run, output_dir, sw_manifest, rasters, provincial)
        clus, hmap, zones_fc = cluster_sw_technology(tech, built, output_dir, groups=geographic_groups)
        summary[tech] = clus["diagnostics"]
        hdb_geoms[tech] = hmap
        payload[tech] = {
            "table": built["table"],
            "cells": built["cells"],
            "clustering": clus,
            "zones": zones_fc,
            "parents_fc": parent_geojson(built["table"]["metadata"], built["parents"]),
            "screening": sw_screening_images(output_dir / tech / "status.tif", max_dim=2000),
            "links": [
                {"href": f"{tech}/Location%20Clusters.csv", "title": f"{tech.title()} candidate fragments + Ward & HDBSCAN IDs (CSV)"},
                {"href": f"{tech}/Cluster%20Summary.csv", "title": f"{tech.title()} REZ zone summaries & est. MW (CSV)"},
                {"href": f"{tech}/Candidate%20Locations.csv", "title": f"{tech.title()} full attributes table (CSV)"},
            ],
        }
        del built
        gc.collect()

    regional_stats = export_county_and_shared_grid(output_dir, payload, hdb_geoms)
    fig_path = make_sw_comparison_figure(output_dir, screening_run, payload)
    viewer_path = build_sw_viewer(output_dir, screening_run, payload)
    after_map = check_map_unchanged()
    if before_map != after_map:
        raise RuntimeError("Protected main map files changed unexpectedly")

    manifest = {
        "run_id": output_dir.name,
        "created_toronto": datetime.now(ZoneInfo("America/Toronto")).isoformat(),
        "screening_run": relative(screening_run),
        "viewer": relative(viewer_path),
        "viewer_mb": round(viewer_path.stat().st_size / 1e6, 2),
        "figure": relative(fig_path),
        "scoring_enabled": False,
        "ranking_enabled": False,
        "models_included": ["geographic", "two_stage", "hdbscan"],
        "diagnostics": summary,
        "regional_summary": regional_stats,
        "map_protection": after_map,
    }
    write_json(output_dir / "run.json", manifest)
    print(f"Built viewer: {relative(viewer_path)} ({manifest['viewer_mb']} MB)", flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screening-run", type=Path, default=ROOT / "outputs/screening/2026-11-29-sw-ontario-osm-01")
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/clustering/2026-11-29-sw-ontario-osm-01")
    parser.add_argument("--geographic-groups", type=int, default=12)
    args = parser.parse_args()
    run_pipeline(args.screening_run, args.output, args.geographic_groups)


if __name__ == "__main__":
    main()
