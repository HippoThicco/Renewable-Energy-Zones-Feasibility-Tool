"""Generate compact, verified GeoJSON and PNG display snapshots of the Nov 28
OpenStreetMap hybrid screening, StatCan 2021 settlements, and Ward/HDBSCAN REZ
pilot results for inclusion in the main Ontario REZ Screening Map.

Reads only local cached inputs and saved outputs; performs zero network calls
and leaves all existing snapshots, provenance files, and historical runs untouched.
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
from PIL import Image
import pyogrio
from pyproj import Transformer
import rasterio
from rasterio.transform import Affine, array_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject
import shapely
from shapely.geometry import box, mapping, shape
from shapely.ops import transform as project

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/screening"))

from run_osm_reviewed_pilot import clean_geoms, extract_osm_categories, parse_hstore  # noqa: E402

SNAPSHOTS_DIR = ROOT / "data" / "snapshots"
PROVENANCE_DIR = ROOT / "data" / "provenance"

OSM_RAW_DIR = ROOT / "data" / "screening" / "raw" / "2026-11-28" / "osm"
STATCAN_POP_PATH = OSM_RAW_DIR / "statcan_population_centres_2021_ontario.geojson"

PILOT_RUNS = {
    "wellington_dufferin": {
        "label": "Wellington–Dufferin",
        "osm_xml": OSM_RAW_DIR / "wellington_dufferin.osm",
        "screening_dir": ROOT / "outputs" / "screening" / "2026-11-28-wellington-dufferin-osm-01",
        "clustering_dir": ROOT / "outputs" / "clustering" / "2026-11-28-wellington-dufferin-osm-02",
    },
    "huntsville": {
        "label": "Huntsville",
        "osm_xml": OSM_RAW_DIR / "huntsville.osm",
        "screening_dir": ROOT / "outputs" / "screening" / "2026-11-28-huntsville-osm-01",
        "clustering_dir": ROOT / "outputs" / "clustering" / "2026-11-28-huntsville-osm-02",
    },
}

SCREEN_STATUS_RGBA = np.array(
    [
        [0, 0, 0, 0],
        [197, 77, 76, 200],
        [225, 169, 55, 200],
        [27, 138, 90, 235],
    ],
    dtype="uint8",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def round_coords(obj, decimals: int = 5):
    if isinstance(obj, list):
        return [round_coords(item, decimals) for item in obj]
    if isinstance(obj, tuple):
        return [round_coords(item, decimals) for item in obj]
    if isinstance(obj, float):
        val = round(obj, decimals)
        return 0.0 if val == -0.0 else val
    return obj


def geom_to_wgs84_geojson(geom: shapely.Geometry, src_crs: str, decimals: int = 5) -> dict | None:
    if geom is None or geom.is_empty:
        return None
    if src_crs != "EPSG:4326":
        tr = Transformer.from_crs(src_crs, "EPSG:4326", always_xy=True)
        geom = project(tr.transform, geom)
    if geom is None or geom.is_empty:
        return None
    if not geom.is_valid:
        geom = shapely.make_valid(geom)
    if geom is None or geom.is_empty:
        return None
    m = mapping(geom)
    m["coordinates"] = round_coords(m["coordinates"], decimals)
    return m


def simplify_metric(geom: shapely.Geometry, tolerance_m: float, poly_only: bool = True) -> shapely.Geometry | None:
    if geom is None or geom.is_empty:
        return None
    if not geom.is_valid:
        geom = shapely.make_valid(geom)
    if tolerance_m > 0:
        geom = geom.simplify(tolerance_m, preserve_topology=True)
    if not geom.is_valid:
        geom = shapely.make_valid(geom)
    if geom is None or geom.is_empty:
        return None
    if poly_only:
        if geom.geom_type == "GeometryCollection":
            polys = [g for g in geom.geoms if g.geom_type in {"Polygon", "MultiPolygon"} and not g.is_empty]
            if not polys:
                return None
            geom = shapely.union_all(polys)
        elif geom.geom_type not in {"Polygon", "MultiPolygon"}:
            return None
        if geom.area < 1.0:
            return None
    return geom


def write_geojson(path: Path, features: list[dict]) -> dict:
    if not features:
        raise ValueError(f"Refusing to write empty GeoJSON snapshot: {path.name}")
    fc = {"type": "FeatureCollection", "features": features}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".geojson.part")
    tmp.write_text(json.dumps(fc, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    return {
        "path": str(path.relative_to(ROOT)),
        "feature_count": len(features),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def prepare_statcan_population_centres() -> dict:
    gdf = pyogrio.read_dataframe(STATCAN_POP_PATH)
    gdf = clean_geoms(gdf.to_crs("EPSG:3161"))
    class_map = {
        "4": "Large urban (100,000+)",
        "3": "Medium (30,000–99,999)",
        "2": "Small (1,000–29,999)",
    }
    features = []
    tr_wgs = Transformer.from_crs("EPSG:3161", "EPSG:4326", always_xy=True)
    for _, row in gdf.iterrows():
        geom = simplify_metric(row.geometry, 20.0, poly_only=True)
        if geom is None:
            continue
        geom_wgs = project(tr_wgs.transform, geom)
        m = mapping(geom_wgs)
        m["coordinates"] = round_coords(m["coordinates"], 5)
        pcname = str(row.get("PCNAME") or "").strip()
        pcuid = str(row.get("PCUID") or "").strip()
        pcclass = str(row.get("PCCLASS") or "").strip()
        landarea = row.get("LANDAREA")
        landarea_km2 = round(float(landarea), 2) if landarea is not None and np.isfinite(float(landarea)) else None
        features.append({
            "type": "Feature",
            "geometry": m,
            "properties": {
                "name": pcname,
                "PCNAME": pcname,
                "PCUID": pcuid,
                "PCCLASS": pcclass,
                "PCCLASS_LABEL": class_map.get(pcclass, "Other"),
                "LANDAREA_KM2": landarea_km2,
            },
        })
    return write_geojson(SNAPSHOTS_DIR / "statcan-population-centres-2021-ontario.geojson", features)


def prepare_pilot_windows() -> dict:
    features = []
    tr_wgs = Transformer.from_crs("EPSG:26917", "EPSG:4326", always_xy=True)
    for study_key, spec in PILOT_RUNS.items():
        cfg = json.loads((spec["screening_dir"] / "Study Config.json").read_text(encoding="utf-8"))
        scr = json.loads((spec["screening_dir"] / "run.json").read_text(encoding="utf-8"))
        clu = json.loads((spec["clustering_dir"] / "run.json").read_text(encoding="utf-8"))
        bounds = cfg["bounds"]
        poly = shapely.segmentize(box(*bounds), 1000.0)
        geom_wgs = project(tr_wgs.transform, poly)
        m = mapping(geom_wgs)
        m["coordinates"] = round_coords(m["coordinates"], 5)
        area_km2 = round(((bounds[2] - bounds[0]) * (bounds[3] - bounds[1])) / 1e6, 2)
        solar_diag = clu["diagnostics"]["solar"]
        wind_diag = clu["diagnostics"]["wind"]
        rules = cfg["osm_rules"]
        rules_summary = (
            f"OSM urban/landuse + AAFC developed + {rules['solar_building_clearance_m']:g} m solar / "
            f"{rules['wind_building_setback_m']:g} m wind bldg setbacks + "
            f"{rules['local_road_row_m']:g}–{rules['highway_railway_row_m']:g} m road/rail ROW + "
            f"≥{rules['min_patch_solar_ha']:g} ha solar / ≥{rules['min_patch_wind_ha']:g} ha wind"
        )
        features.append({
            "type": "Feature",
            "geometry": m,
            "properties": {
                "name": f"{spec['label']} OSM Pilot Window",
                "study_id": cfg["study_id"],
                "area_km2": area_km2,
                "solar_viable_km2": round(float(scr["counts"]["solar"]["retained_potential_km2"]), 2),
                "solar_est_mw": round(float(solar_diag["est_total_capacity_mw"]), 1),
                "solar_patches": int(solar_diag["connected_component_count"]),
                "solar_hdbscan_rezs": int(solar_diag["hdbscan_rez_count"]),
                "wind_viable_km2": round(float(scr["counts"]["wind"]["retained_potential_km2"]), 2),
                "wind_est_mw": round(float(wind_diag["est_total_capacity_mw"]), 1),
                "wind_patches": int(wind_diag["connected_component_count"]),
                "rules_summary": rules_summary,
            },
        })
    return write_geojson(SNAPSHOTS_DIR / "osm-pilot-windows.geojson", features)


def classify_osm_occupied_polygon(row: pd.Series) -> tuple[str, str]:
    tags = parse_hstore(row.get("other_tags"))

    def get_tag(k: str) -> str:
        val = row.get(k) if k in row.index else None
        if val is not None and str(val) != "None" and not pd.isna(val):
            return str(val).strip().lower()
        return tags.get(k, "").strip().lower()

    lu = get_tag("landuse")
    le = get_tag("leisure")
    am = get_tag("amenity")
    to = get_tag("tourism")
    mm = get_tag("man_made")
    mi = get_tag("military")

    primary_tag = ""
    for k, v in [("landuse", lu), ("leisure", le), ("amenity", am), ("tourism", to), ("man_made", mm), ("military", mi)]:
        if v and v != "no":
            primary_tag = f"{k}={v}"
            break

    if lu == "residential":
        cat = "Residential"
    elif lu in {"commercial", "retail", "industrial", "garages", "depot", "port", "harbour", "construction"}:
        cat = "Commercial & industrial"
    elif (le and le != "no") or lu in {"recreation_ground", "village_green", "winter_sports", "fairground", "allotments"} or (to and to != "no"):
        cat = "Parks, golf & recreation"
    else:
        cat = "Institutional, quarry & other"
    return cat, primary_tag or "occupied"


def prepare_osm_occupied_and_substations() -> tuple[dict, dict, dict]:
    occ_features = []
    line_features = []
    sub_features = []
    tr_wgs = Transformer.from_crs("EPSG:26917", "EPSG:4326", always_xy=True)

    for study_key, spec in PILOT_RUNS.items():
        cfg = json.loads((spec["screening_dir"] / "Study Config.json").read_text(encoding="utf-8"))
        domain_box = box(*cfg["bounds"])
        osm = extract_osm_categories(spec["osm_xml"], domain_box)

        # 1. Occupied landuse polygons clipped strictly to domain_box
        occ = osm["occupied_landuse"]
        if len(occ):
            clipped = occ.copy()
            clipped.geometry = clipped.geometry.intersection(domain_box)
            clipped = clean_geoms(clipped)
            for _, row in clipped.iterrows():
                geom = simplify_metric(row.geometry, 10.0, poly_only=True)
                if geom is None:
                    continue
                cat, tag_str = classify_osm_occupied_polygon(row)
                raw_name = row.get("name")
                clean_name = str(raw_name).strip() if raw_name is not None and str(raw_name) != "None" and not pd.isna(raw_name) else ""
                display_name = clean_name if clean_name else f"{cat} ({tag_str})"
                m = mapping(project(tr_wgs.transform, geom))
                m["coordinates"] = round_coords(m["coordinates"], 5)
                occ_features.append({
                    "type": "Feature",
                    "geometry": m,
                    "properties": {
                        "name": display_name,
                        "osm_category": cat,
                        "osm_tag": tag_str,
                        "study": spec["label"],
                    },
                })

        # 2. Power lines from saved osm_power_context.gpkg clipped to domain_box
        gpkg = spec["screening_dir"] / "osm_power_context.gpkg"
        layers = set(pyogrio.list_layers(gpkg)[:, 0].tolist())
        if "power_lines" in layers:
            pl_df = pyogrio.read_dataframe(gpkg, layer="power_lines")
            pl_df.geometry = pl_df.geometry.intersection(domain_box)
            pl_df = clean_geoms(pl_df)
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
                geom = simplify_metric(row.geometry, 10.0, poly_only=False)
                if geom is None or geom.is_empty:
                    continue
                m = mapping(project(tr_wgs.transform, geom))
                m["coordinates"] = round_coords(m["coordinates"], 5)
                line_features.append({
                    "type": "Feature",
                    "geometry": m,
                    "properties": {
                        "name": f"OSM Power Line · {band}",
                        "study": spec["label"],
                        "osm_voltage": v_label,
                        "voltage_band": band,
                    },
                })

        # 3. Power polygons & substation points (buffered 25 m for visibility when point-only)
        sub_geoms = []
        if "power_polygons" in layers:
            pp_df = pyogrio.read_dataframe(gpkg, layer="power_polygons")
            pp_df.geometry = pp_df.geometry.intersection(domain_box)
            pp_df = clean_geoms(pp_df)
            sub_geoms.extend(pp_df.geometry.tolist())
        if len(osm["substation_points"]):
            pts = osm["substation_points"].copy()
            pts = pts[pts.intersects(domain_box)]
            for g in pts.geometry:
                sub_geoms.append(g.buffer(25.0, quad_segs=12))
        for raw_g in sub_geoms:
            geom = simplify_metric(raw_g, 5.0, poly_only=True)
            if geom is None:
                continue
            area_ha = round(float(geom.area) / 10_000.0, 2)
            m = mapping(project(tr_wgs.transform, geom))
            m["coordinates"] = round_coords(m["coordinates"], 5)
            sub_features.append({
                "type": "Feature",
                "geometry": m,
                "properties": {
                    "name": f"OSM Substation / Power Site · {spec['label']}",
                    "study": spec["label"],
                    "area_ha": area_ha,
                },
            })

    occ_rec = write_geojson(SNAPSHOTS_DIR / "osm-occupied-landuse-pilots.geojson", occ_features)
    line_rec = write_geojson(SNAPSHOTS_DIR / "osm-power-lines-pilots.geojson", line_features)
    sub_rec = write_geojson(SNAPSHOTS_DIR / "osm-power-substations-pilots.geojson", sub_features)
    return occ_rec, line_rec, sub_rec


def prepare_cluster_snapshots() -> tuple[dict, dict, dict]:
    hdb_solar_features = []
    ward_solar_features = []
    wind_features = []

    tr_to_metric = Transformer.from_crs("EPSG:4326", "EPSG:26917", always_xy=True)
    tr_to_wgs = Transformer.from_crs("EPSG:26917", "EPSG:4326", always_xy=True)

    def convert_cluster_feature(feat: dict, study_label: str, tech: str, model_id: str, tol_m: float) -> dict | None:
        geom = project(tr_to_metric.transform, shape(feat["geometry"]))
        geom = simplify_metric(geom, tol_m, poly_only=True)
        if geom is None:
            return None
        m = mapping(project(tr_to_wgs.transform, geom))
        m["coordinates"] = round_coords(m["coordinates"], 5)
        p = feat["properties"]
        means = p.get("means") or {}
        cid = int(p["cluster_id"])
        area_km2 = round(float(p["area_km2"]), 3)
        area_ha = round(float(p["area_km2"]) * 100.0, 1)
        zone_label = str(p.get("zone_label") or f"Group {cid}")
        is_outlier = bool(p.get("is_outlier_pool") or cid == 0)

        props = {
            "name": f"{study_label} · {'Standalone Outlier Patches' if is_outlier else zone_label}",
            "study": study_label,
            "zone_label": zone_label,
            "area_km2": area_km2,
            "area_ha": area_ha,
            "est_capacity_mw": round(float(p["est_capacity_mw"]), 1),
            "n_components": int(p["n_components"]),
            "mean_slope_deg": round(float(means["slope_mean_deg"]), 2) if means.get("slope_mean_deg") is not None else None,
            "mean_grid_line_km": round(float(means["nearest_hydro_lines_km"]), 2) if means.get("nearest_hydro_lines_km") is not None else None,
            "mean_grid_site_km": round(float(means["nearest_hydro_sites_km"]), 2) if means.get("nearest_hydro_sites_km") is not None else None,
        }
        if tech == "solar":
            props["mean_solar_ghi"] = round(float(means["solar_ghi_kwh_m2_day"]), 2) if means.get("solar_ghi_kwh_m2_day") is not None else None
        else:
            props["mean_wind_mps"] = round(float(means["wind_mean_mps"]), 2) if means.get("wind_mean_mps") is not None else None

        if model_id == "hdbscan":
            props["zone_type"] = "Standalone outlier" if is_outlier else "Clustered REZ"
        elif model_id == "two_stage":
            props["geographic_group_id"] = p.get("geographic_group_id")
            props["palette_bin"] = "Palette " + "ABCDEF"[(cid - 1) % 6]

        return {"type": "Feature", "geometry": m, "properties": props}

    for study_key, spec in PILOT_RUNS.items():
        study_label = spec["label"]
        solar_path = spec["clustering_dir"] / "solar" / "clusters.geojson"
        if solar_path.exists():
            solar_fc = json.loads(solar_path.read_text(encoding="utf-8"))
            for feat in solar_fc["features"]:
                mid = feat["properties"].get("model_id")
                if mid == "hdbscan":
                    out = convert_cluster_feature(feat, study_label, "solar", "hdbscan", 10.0)
                    if out:
                        hdb_solar_features.append(out)
                elif mid == "two_stage":
                    out = convert_cluster_feature(feat, study_label, "solar", "two_stage", 15.0)
                    if out:
                        ward_solar_features.append(out)

        wind_path = spec["clustering_dir"] / "wind" / "clusters.geojson"
        if wind_path.exists():
            wind_fc = json.loads(wind_path.read_text(encoding="utf-8"))
            for feat in wind_fc["features"]:
                if feat["properties"].get("model_id") == "hdbscan":
                    out = convert_cluster_feature(feat, study_label, "wind", "hdbscan", 10.0)
                    if out:
                        wind_features.append(out)

    hdb_rec = write_geojson(SNAPSHOTS_DIR / "osm-solar-hdbscan-pilots.geojson", hdb_solar_features)
    ward_rec = write_geojson(SNAPSHOTS_DIR / "osm-solar-ward-pilots.geojson", ward_solar_features)
    wind_rec = write_geojson(SNAPSHOTS_DIR / "osm-wind-rez-pilots.geojson", wind_features)
    return hdb_rec, ward_rec, wind_rec


def prepare_screening_png(tif_path: Path, png_name: str, meta_name: str, title: str, min_ha: float) -> dict:
    with rasterio.open(tif_path) as ds:
        dst_transform, dst_width, dst_height = calculate_default_transform(
            ds.crs, "EPSG:3857", ds.width, ds.height, *ds.bounds
        )
        max_dim = max(dst_width, dst_height)
        if max_dim > 1800:
            scale = max_dim / 1800.0
            new_w = max(1, int(round(dst_width / scale)))
            new_h = max(1, int(round(dst_height / scale)))
            sx = dst_width / new_w
            sy = dst_height / new_h
            dst_transform = dst_transform * Affine.scale(sx, sy)
            dst_width, dst_height = new_w, new_h

        warped = np.zeros((dst_height, dst_width), dtype="uint8")
        reproject(
            rasterio.band(ds, 1),
            warped,
            src_transform=ds.transform,
            src_crs=ds.crs,
            dst_transform=dst_transform,
            dst_crs="EPSG:3857",
            src_nodata=0,
            dst_nodata=0,
            resampling=Resampling.nearest,
        )

    rgba = SCREEN_STATUS_RGBA[np.where(warped <= 3, warped, 0)]
    png_path = SNAPSHOTS_DIR / png_name
    tmp_png = png_path.with_suffix(".png.part")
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


def main() -> None:
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    PROVENANCE_DIR.mkdir(parents=True, exist_ok=True)

    print("1/5 Preparing StatCan 2021 Ontario Population Centres ...", flush=True)
    statcan_rec = prepare_statcan_population_centres()
    print("   ->", statcan_rec, flush=True)

    print("2/5 Preparing OSM Pilot Study Windows ...", flush=True)
    windows_rec = prepare_pilot_windows()
    print("   ->", windows_rec, flush=True)

    print("3/5 Preparing OSM Occupied Land Use, Power Lines & Substations ...", flush=True)
    occ_rec, line_rec, sub_rec = prepare_osm_occupied_and_substations()
    print("   -> occupied:", occ_rec, flush=True)
    print("   -> lines:", line_rec, flush=True)
    print("   -> substations:", sub_rec, flush=True)

    print("4/5 Preparing Solar HDBSCAN, Connected Ward & Wind REZ Snapshots ...", flush=True)
    hdb_rec, ward_rec, wind_rec = prepare_cluster_snapshots()
    print("   -> solar HDBSCAN:", hdb_rec, flush=True)
    print("   -> solar Ward:", ward_rec, flush=True)
    print("   -> wind REZ:", wind_rec, flush=True)

    print("5/5 Preparing 20 m OSM Screening Overlay PNGs ...", flush=True)
    wd_scr = PILOT_RUNS["wellington_dufferin"]["screening_dir"]
    hv_scr = PILOT_RUNS["huntsville"]["screening_dir"]
    png_recs = {
        "osm_screen_wd_solar": prepare_screening_png(
            wd_scr / "solar_status.tif",
            "osm-screen-wd-solar.png",
            "osm-screen-wd-solar.json",
            "Wellington–Dufferin Solar OSM Screening (20 m)",
            5.0,
        ),
        "osm_screen_wd_wind": prepare_screening_png(
            wd_scr / "wind_status.tif",
            "osm-screen-wd-wind.png",
            "osm-screen-wd-wind.json",
            "Wellington–Dufferin Wind OSM Screening (20 m)",
            25.0,
        ),
        "osm_screen_hv_solar": prepare_screening_png(
            hv_scr / "solar_status.tif",
            "osm-screen-hv-solar.png",
            "osm-screen-hv-solar.json",
            "Huntsville Solar OSM Screening (20 m)",
            5.0,
        ),
    }
    for k, v in png_recs.items():
        print(f"   -> {k}: {v}", flush=True)

    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "public_sources_only": True,
        "geojson_snapshots": {
            "statcan_pop_centres": statcan_rec,
            "osm_pilot_windows": windows_rec,
            "osm_occupied_landuse": occ_rec,
            "osm_power_lines": line_rec,
            "osm_power_substations": sub_rec,
            "osm_solar_hdbscan": hdb_rec,
            "osm_solar_ward": ward_rec,
            "osm_wind_rez": wind_rec,
        },
        "raster_snapshots": png_recs,
    }
    prov_path = PROVENANCE_DIR / "osm_map_layers_provenance.json"
    prov_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Saved provenance summary:", prov_path.relative_to(ROOT), flush=True)


if __name__ == "__main__":
    main()
