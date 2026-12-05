"""Generate compact, verified GeoJSON and PNG display snapshots of the
Southwestern Ontario 50 m hybrid OSM + Official REZ screening and clustering
results for integration into the main Ontario REZ Screening Map.

Reads ONLY local saved SW Ontario outputs; performs zero network calls and
never modifies historical Nov 25-28 files or existing baselines.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
from pyproj import Transformer
import shapely
from shapely.geometry import mapping, shape
from shapely.ops import transform as project

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from prepare_osm_map_layers import (  # noqa: E402
    PROVENANCE_DIR,
    SNAPSHOTS_DIR,
    prepare_screening_png,
    round_coords,
    sha256_file,
    simplify_metric,
    write_geojson,
)

CRS = "EPSG:26917"
SW_SCREEN_DIR = ROOT / "outputs" / "screening" / "2026-11-29-sw-ontario-osm-01"
SW_CLUST_DIR = ROOT / "outputs" / "clustering" / "2026-11-29-sw-ontario-osm-01"
SW_BND_GPKG = ROOT / "data" / "screening" / "prepared" / "sw_ontario" / "sw_ontario_boundary.gpkg"
WCO_PATH = ROOT / "data" / "public_sources" / "wco-september-2025.json"


def _clean_region_name(val, fallback: str) -> str:
    if val is None or pd.isna(val) or str(val).strip() in ("", "None"):
        return fallback
    return str(val).strip()


def prepare_sw_boundary_snapshot() -> dict:
    munis = pyogrio.read_dataframe(SW_BND_GPKG, layer="municipalities").to_crs(CRS)
    wco = json.loads(WCO_PATH.read_text(encoding="utf-8"))
    listed_ids = {
        str(e["official_boundary_match"]["id"])
        for e in wco["entries"]
        if e.get("official_boundary_match") and e["official_boundary_match"]["tier"] != "Upper Tier Municipality"
    }
    munis["region_name"] = [
        _clean_region_name(r.get("UPPER_TIER_MUNICIPALITY"), str(r["MUNICIPAL_NAME"]))
        for _, r in munis.iterrows()
    ]
    munis["mid_str"] = munis["MUNID"].astype(str).str.replace(r"\.0$", "", regex=True)
    munis["is_unwilling"] = munis["mid_str"].isin(listed_ids)

    county_csv = pd.read_csv(SW_CLUST_DIR / "County Summary.csv")
    tr_wgs = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)

    features = []
    for region_name, grp in munis.groupby("region_name", sort=True):
        raw_geom = shapely.union_all(grp.geometry.array)
        geom = simplify_metric(raw_geom, 150.0, poly_only=True)
        if geom is None:
            continue
        m = mapping(project(tr_wgs.transform, geom))
        m["coordinates"] = round_coords(m["coordinates"], 4)

        n_munis = int(grp["MUNICIPAL_NAME"].nunique())
        n_unw = int(grp[grp["is_unwilling"]]["MUNICIPAL_NAME"].nunique())
        if n_unw == n_munis:
            wco_profile = "All municipalities listed (wind)"
        elif n_unw > 0:
            wco_profile = "Mixed (partial WCO wind list)"
        else:
            wco_profile = "No direct WCO wind listings"

        sol = county_csv[(county_csv["upper_tier_region"] == region_name) & (county_csv["technology"] == "solar")]
        wnd = county_csv[(county_csv["upper_tier_region"] == region_name) & (county_csv["technology"] == "wind")]

        features.append({
            "type": "Feature",
            "geometry": m,
            "properties": {
                "name": region_name,
                "region_name": region_name,
                "municipalities_count": n_munis,
                "wco_unwilling_count": n_unw,
                "wco_profile": wco_profile,
                "land_area_km2": round(float(raw_geom.area) / 1e6, 1),
                "solar_viable_km2": round(float(sol["viable_km2"].sum()), 2) if len(sol) else 0.0,
                "solar_est_mw": round(float(sol["est_capacity_mw"].sum()), 1) if len(sol) else 0.0,
                "wind_viable_km2": round(float(wnd["viable_km2"].sum()), 2) if len(wnd) else 0.0,
                "wind_est_mw": round(float(wnd["est_capacity_mw"].sum()), 1) if len(wnd) else 0.0,
            },
        })

    return write_geojson(SNAPSHOTS_DIR / "sw-ontario-study-boundary.geojson", features)


def _wmean(rows: list[dict], key: str, digits: int = 2):
    vals, weights = [], []
    for r in rows:
        v = r.get(key)
        if v is None or v == "":
            continue
        fv = float(v)
        if np.isfinite(fv):
            vals.append(fv)
            weights.append(float(r["area_km2"]))
    if not vals:
        return None
    return round(float(np.average(vals, weights=weights)), digits)


def _dominant_by_area(rows: list[dict], key: str) -> str:
    totals: dict[str, float] = {}
    for r in rows:
        val = str(r.get(key) or "").strip()
        if val:
            totals[val] = totals.get(val, 0.0) + float(r["area_km2"])
    return max(totals.items(), key=lambda kv: kv[1])[0] if totals else ""


def _top_regions_summary(rows: list[dict], limit: int = 2) -> str:
    totals: dict[str, float] = {}
    for r in rows:
        val = str(r.get("upper_tier_municipality") or "").strip()
        if val:
            totals[val] = totals.get(val, 0.0) + float(r["area_km2"])
    ordered = [k for k, _ in sorted(totals.items(), key=lambda kv: -kv[1])]
    if len(ordered) <= limit:
        return ", ".join(ordered)
    return ", ".join(ordered[:limit]) + f" (+{len(ordered) - limit} more)"


def _connected_wind_patch_features(_tr_to_m: Transformer) -> list[tuple[dict, object]]:
    import rasterio  # noqa: E402
    from rasterio.features import shapes  # noqa: E402

    table = json.loads((SW_CLUST_DIR / "wind" / "location_table.json").read_text(encoding="utf-8"))
    rows = table["rows"]
    with rasterio.open(SW_SCREEN_DIR / "wind_patches.tif") as ds_p:
        patch_arr = ds_p.read(1)
        transform = ds_p.transform
    with rasterio.open(SW_CLUST_DIR / "wind" / "node_labels.tif") as ds_n:
        node_arr = ds_n.read(1)

    patch_ids = [int(pid) for pid in np.unique(patch_arr) if pid > 0]
    parts_by_pid: dict[int, list] = {pid: [] for pid in patch_ids}
    for geom_dict, val in shapes(patch_arr, mask=(patch_arr > 0), transform=transform, connectivity=4):
        parts_by_pid[int(val)].append(shape(geom_dict))

    patches: list[dict] = []
    for pid in patch_ids:
        node_idxs = [int(nid) - 1 for nid in np.unique(node_arr[patch_arr == pid]) if nid > 0]
        m_rows = [rows[idx] for idx in node_idxs]
        m_geom = shapely.union_all(parts_by_pid[pid])
        area_km2 = sum(float(r["area_km2"]) for r in m_rows)
        patches.append({"area_km2": area_km2, "geom": m_geom, "rows": m_rows})

    patches.sort(key=lambda p: -p["area_km2"])
    out = []
    for rank, patch in enumerate(patches, start=1):
        m_rows = patch["rows"]
        dom_muni = _dominant_by_area(m_rows, "municipality")
        dom_upper = _dominant_by_area(m_rows, "upper_tier_municipality")
        area_km2 = float(patch["area_km2"])
        props = {
            "name": f"SW Ontario Wind Pocket #{rank} · {dom_muni}",
            "study": "Southwestern Ontario (50 m)",
            "zone_label": f"Standalone Wind Patch {rank} ({dom_muni})",
            "zone_type": "Standalone outlier",
            "municipality": dom_muni,
            "upper_tier_region": dom_upper,
            "area_km2": round(area_km2, 3),
            "area_ha": round(area_km2 * 100.0, 1),
            "est_capacity_mw": round(area_km2 * 4.0, 2),
            "n_components": 1,
            "mean_wind_mps": _wmean(m_rows, "wind_mean_mps", 2),
            "mean_slope_deg": _wmean(m_rows, "slope_mean_deg", 2),
            "mean_grid_line_km": _wmean(m_rows, "nearest_grid_line_km", 2),
            "mean_grid_site_km": _wmean(m_rows, "nearest_grid_site_km", 2),
        }
        out.append((props, patch["geom"]))
    return out


def prepare_sw_hdbscan_snapshot(
    tech: str,
    out_name: str,
    initial_tol_m: float,
    max_bytes: int,
    clust_dir: Path = SW_CLUST_DIR,
    study_label: str = "Southwestern Ontario (50 m)",
) -> dict:
    src = clust_dir / tech / "clusters.geojson"
    fc = json.loads(src.read_text(encoding="utf-8"))
    tr_to_m = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
    tr_to_wgs = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)

    raw_feats = [f for f in fc["features"] if f["properties"].get("model_id") == "hdbscan"]
    all_outlier = bool(raw_feats) and all(int(f["properties"].get("cluster_id", 0)) == 0 for f in raw_feats)

    if tech == "wind" and all_outlier and clust_dir == SW_CLUST_DIR:
        patch_items = _connected_wind_patch_features(tr_to_m)
        tol = initial_tol_m
        out_path = SNAPSHOTS_DIR / out_name
        while True:
            features = []
            for props, mg in patch_items:
                sg = simplify_metric(mg, tol, poly_only=True)
                if sg is None:
                    continue
                m = mapping(project(tr_to_wgs.transform, sg))
                m["coordinates"] = round_coords(m["coordinates"], 4)
                features.append({"type": "Feature", "geometry": m, "properties": props})
            rec = write_geojson(out_path, features)
            if rec["bytes"] <= max_bytes or tol >= 250.0:
                rec["simplify_tolerance_m"] = tol
                rec["individual_wind_pockets"] = len(features)
                return rec
            tol += 25.0

    # Clustered REZs (e.g. Solar 13 REZs + 1 Outlier pool, or Wind no-550m REZs): enrich with upper_tier_region summary
    clus_json = json.loads((clust_dir / tech / "clustering.json").read_text(encoding="utf-8"))
    tbl_json = json.loads((clust_dir / tech / "location_table.json").read_text(encoding="utf-8"))
    hdb_labels = clus_json["models"]["hdbscan"]["labels"]
    rows_by_cid: dict[int, list[dict]] = {}
    for cid_val, r in zip(hdb_labels, tbl_json["rows"]):
        rows_by_cid.setdefault(int(cid_val), []).append(r)

    metric_geoms = [project(tr_to_m.transform, shape(f["geometry"])) for f in raw_feats]

    tol = initial_tol_m
    out_path = SNAPSHOTS_DIR / out_name
    while True:
        features = []
        for f, mg in zip(raw_feats, metric_geoms):
            sg = simplify_metric(mg, tol, poly_only=True)
            if sg is None:
                continue
            m = mapping(project(tr_to_wgs.transform, sg))
            m["coordinates"] = round_coords(m["coordinates"], 4)
            p = f["properties"]
            means = p.get("means") or {}
            cid = int(p["cluster_id"])
            is_outlier = bool(p.get("is_outlier_pool") or cid == 0)
            zone_label = str(p.get("zone_label") or f"Group {cid}")
            c_rows = rows_by_cid.get(cid, [])
            props = {
                "name": f"SW Ontario · {'Standalone Outlier Patches' if is_outlier else zone_label}",
                "study": study_label,
                "zone_label": zone_label,
                "zone_type": "Standalone outlier" if is_outlier else "Clustered REZ",
                "upper_tier_region": _top_regions_summary(c_rows),
                "area_km2": round(float(p["area_km2"]), 3),
                "area_ha": round(float(p["area_km2"]) * 100.0, 1),
                "est_capacity_mw": round(float(p["est_capacity_mw"]), 1),
                "n_components": int(p["n_components"]),
                "mean_slope_deg": round(float(means["slope_mean_deg"]), 2) if means.get("slope_mean_deg") is not None else None,
                "mean_grid_line_km": round(float(means["nearest_grid_line_km"]), 2) if means.get("nearest_grid_line_km") is not None else None,
                "mean_grid_site_km": round(float(means["nearest_grid_site_km"]), 2) if means.get("nearest_grid_site_km") is not None else None,
            }
            if tech == "solar":
                props["mean_solar_ghi"] = round(float(means["solar_ghi_kwh_m2_day"]), 2) if means.get("solar_ghi_kwh_m2_day") is not None else None
            else:
                props["mean_wind_mps"] = round(float(means["wind_mean_mps"]), 2) if means.get("wind_mean_mps") is not None else None
            features.append({"type": "Feature", "geometry": m, "properties": props})

        rec = write_geojson(out_path, features)
        if rec["bytes"] <= max_bytes or tol >= 250.0:
            rec["simplify_tolerance_m"] = tol
            return rec
        tol += 25.0


def prepare_sw_hv_lines_snapshot(max_bytes: int = 2_000_000) -> dict:
    pl_df = pyogrio.read_dataframe(SW_SCREEN_DIR / "osm_power_context.gpkg", layer="power_lines").to_crs(CRS)

    rows = []
    for _, row in pl_df.iterrows():
        raw_v = str(row.get("osm_voltage") or "").strip()
        nums = [int(x) for x in re.findall(r"\d+", raw_v)]
        max_kv = max(nums) / 1000.0 if nums else 0.0
        if max_kv >= 400:
            band = "500 kV"
        elif max_kv >= 200:
            band = "230 kV"
        elif max_kv >= 100:
            band = "115 kV"
        else:
            band = "Other / unspecified"
        v_label = f"{max_kv:g} kV ({raw_v})" if nums else "Unspecified voltage"
        rows.append({"voltage_band": band, "osm_voltage": v_label, "geometry": row.geometry})

    df = gpd.GeoDataFrame(rows, crs=CRS)
    tr_wgs = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)

    out_path = SNAPSHOTS_DIR / "sw-ontario-osm-hv-lines.geojson"
    for tol, hv_only in [(60.0, False), (90.0, False), (60.0, True), (100.0, True)]:
        sub = df[df["voltage_band"].isin({"500 kV", "230 kV", "115 kV"})] if hv_only else df
        features = []
        for (band, v_label), grp in sub.groupby(["voltage_band", "osm_voltage"], sort=True):
            merged = shapely.line_merge(shapely.union_all(grp.geometry.array))
            sg = simplify_metric(merged, tol, poly_only=False)
            if sg is None or sg.is_empty:
                continue
            m = mapping(project(tr_wgs.transform, sg))
            m["coordinates"] = round_coords(m["coordinates"], 4)
            features.append({
                "type": "Feature",
                "geometry": m,
                "properties": {
                    "name": f"SW Ontario OSM Power Line · {band}",
                    "voltage_band": band,
                    "osm_voltage": v_label,
                    "study": "Southwestern Ontario",
                },
            })
        rec = write_geojson(out_path, features)
        if rec["bytes"] <= max_bytes:
            rec["simplify_tolerance_m"] = tol
            rec["hv_only_filtered"] = hv_only
            return rec
    return rec


def main() -> None:
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    PROVENANCE_DIR.mkdir(parents=True, exist_ok=True)

    print("1/5 Preparing SW Ontario Study Boundary & Regional Summary ...", flush=True)
    bnd_rec = prepare_sw_boundary_snapshot()
    print("   ->", bnd_rec, flush=True)

    print("2/5 Preparing SW Ontario 50 m Screening PNG Overlays ...", flush=True)
    from prepare_osm_map_layers import SCREEN_STATUS_RGBA  # noqa: E402
    import rasterio  # noqa: E402
    from rasterio.transform import Affine, array_bounds  # noqa: E402
    from rasterio.warp import Resampling, calculate_default_transform, reproject  # noqa: E402
    from PIL import Image  # noqa: E402

    def build_png_2200(tif_path: Path, png_name: str, meta_name: str, title: str, min_ha: float) -> dict:
        with rasterio.open(tif_path) as ds:
            dst_transform, dst_width, dst_height = calculate_default_transform(
                ds.crs, "EPSG:3857", ds.width, ds.height, *ds.bounds
            )
            max_dim = max(dst_width, dst_height)
            if max_dim > 2200:
                scale = max_dim / 2200.0
                new_w = max(1, int(round(dst_width / scale)))
                new_h = max(1, int(round(dst_height / scale)))
                dst_transform = dst_transform * Affine.scale(dst_width / new_w, dst_height / new_h)
                dst_width, dst_height = new_w, new_h
            warped = np.zeros((dst_height, dst_width), dtype="uint8")
            reproject(
                rasterio.band(ds, 1), warped, src_transform=ds.transform, src_crs=ds.crs,
                dst_transform=dst_transform, dst_crs="EPSG:3857", src_nodata=0, dst_nodata=0, resampling=Resampling.nearest,
            )
        rgba = SCREEN_STATUS_RGBA[np.where(warped <= 3, warped, 0)]
        png_path = SNAPSHOTS_DIR / png_name
        tmp_png = png_path.with_suffix(".part.png")
        Image.fromarray(rgba, mode="RGBA").save(tmp_png, format="PNG", optimize=True)
        tmp_png.replace(png_path)
        west_m, south_m, east_m, north_m = array_bounds(dst_height, dst_width, dst_transform)
        lon, lat = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True).transform([west_m, east_m], [south_m, north_m])
        meta_path = PROVENANCE_DIR / meta_name
        meta = {
            "title": title,
            "source_raster": str(tif_path.relative_to(ROOT)),
            "source_raster_sha256": sha256_file(tif_path),
            "minimum_contiguous_patch_ha": min_ha,
            "display_crs": "EPSG:3857",
            "display_bounds_epsg4326": [float(lon[0]), float(lat[0]), float(lon[1]), float(lat[1])],
            "display_bounds_epsg3857": [float(west_m), float(south_m), float(east_m), float(north_m)],
            "display_width": int(dst_width),
            "display_height": int(dst_height),
            "status_counts_display": {
                "excluded": int(np.count_nonzero(warped == 1)),
                "sliver_below_min_ha": int(np.count_nonzero(warped == 2)),
                "viable_rez": int(np.count_nonzero(warped == 3)),
            },
            "output_sha256": sha256_file(png_path),
        }
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return {
            "png_path": str(png_path.relative_to(ROOT)),
            "png_bytes": png_path.stat().st_size,
            "png_sha256": meta["output_sha256"],
            "meta_path": str(meta_path.relative_to(ROOT)),
            "meta_sha256": sha256_file(meta_path),
            "dimensions": [int(dst_width), int(dst_height)],
        }

    png_solar = build_png_2200(SW_SCREEN_DIR / "solar_status.tif", "sw-ontario-screen-solar.png", "sw-ontario-screen-solar.json", "Southwestern Ontario Solar OSM Screening (50 m)", 5.0)
    png_wind = build_png_2200(SW_SCREEN_DIR / "wind_status.tif", "sw-ontario-screen-wind.png", "sw-ontario-screen-wind.json", "Southwestern Ontario Wind OSM Screening (50 m)", 25.0)
    sw_no550_screen = ROOT / "outputs" / "screening" / "2026-11-29-sw-ontario-osm-02-wind-no550m"
    sw_no550_clust = ROOT / "outputs" / "clustering" / "2026-11-29-sw-ontario-osm-02-wind-no550m"
    png_wind_no550 = build_png_2200(
        sw_no550_screen / "wind_status.tif",
        "sw-ontario-screen-wind-no550m.png",
        "sw-ontario-screen-wind-no550m.json",
        "Southwestern Ontario Wind OSM Screening · No 550 m Building Setback (50 m)",
        25.0,
    )
    print("   -> solar 2200:", png_solar, flush=True)
    print("   -> wind 2200:", png_wind, flush=True)
    print("   -> wind no-550m 2200:", png_wind_no550, flush=True)

    print("3/6 Preparing SW Ontario Solar HDBSCAN Snapshot ...", flush=True)
    sol_hdb = prepare_sw_hdbscan_snapshot("solar", "sw-ontario-solar-hdbscan.geojson", 75.0, 5_000_000)
    print("   ->", sol_hdb, flush=True)

    print("4/6 Preparing SW Ontario Wind HDBSCAN Snapshot ...", flush=True)
    wnd_hdb = prepare_sw_hdbscan_snapshot("wind", "sw-ontario-wind-hdbscan.geojson", 50.0, 3_000_000)
    print("   ->", wnd_hdb, flush=True)

    print("5/6 Preparing SW Ontario Wind No-550m HDBSCAN Snapshot ...", flush=True)
    wnd_no550_hdb = prepare_sw_hdbscan_snapshot(
        "wind",
        "sw-ontario-wind-no550m-hdbscan.geojson",
        50.0,
        3_000_000,
        clust_dir=sw_no550_clust,
        study_label="Southwestern Ontario (50 m · Wind No-550m)",
    )
    print("   ->", wnd_no550_hdb, flush=True)

    print("6/6 Preparing SW Ontario OSM HV Power Lines Snapshot ...", flush=True)
    hv_rec = prepare_sw_hv_lines_snapshot(2_000_000)
    print("   ->", hv_rec, flush=True)

    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "public_sources_only": True,
        "geojson_snapshots": {
            "sw_ontario_boundary": bnd_rec,
            "sw_ontario_solar_hdbscan": sol_hdb,
            "sw_ontario_wind_hdbscan": wnd_hdb,
            "sw_ontario_wind_no550m_hdbscan": wnd_no550_hdb,
            "sw_ontario_osm_hv_lines": hv_rec,
        },
        "raster_snapshots": {
            "sw_ontario_screen_solar": png_solar,
            "sw_ontario_screen_wind": png_wind,
            "sw_ontario_screen_wind_no550m": png_wind_no550,
        },
    }
    prov_path = PROVENANCE_DIR / "sw_map_layers_provenance.json"
    prov_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Saved SW map provenance:", prov_path.relative_to(ROOT), flush=True)


if __name__ == "__main__":
    main()
