"""Hybrid OpenStreetMap + Official Ontario REZ Screening Engine (Score-Free).

Combines:
1. OpenStreetMap human land-use, leisure, institutional, quarry, cemetery, golf,
   park, railway, road, building, aerodrome, and power/substation footprints
2. Statistics Canada 2021 Population Centres + Geospatial Ontario Built-Up Areas
3. AAFC 2025 Satellite Urban/Developed land cover (codes 34 & 35)
4. Unified Buildings (StatCan ODB v3 + LIO + OSM) with realistic clearances:
   - Ground-mounted solar: 50 m building/yard clearance
   - Onshore wind: 550 m O. Reg. 359/09 noise-receptor setback proxy
5. Unified Roads & Active Railways (ORN + OSM) with realistic ROW buffers:
   - Major highways & active railways: 50 m half-width (100 m corridor)
   - Local/secondary/service physical roads: 20 m half-width (40 m corridor)
6. Airport grounds only (0 m outward blanket buffer; aviation review retained)
7. Official Ontario environmental, soil (CLI 1-3), Prime Ag (solar), Crown,
   First Nation Reserve, and Sept 2025 Unwilling Wind Host rules
8. Continuous 4-connected minimum patch filter before clustering:
   - Solar >= 5.0 ha (0.05 km², 125 pixels at 20 m)
   - Wind  >= 25.0 ha (0.25 km², 625 pixels at 20 m)

Preserves all historical runs, raw archives, and main-map files untouched.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re
import sys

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
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scipy.ndimage import label as nd_label  # noqa: E402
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
from regional_vector_masks import source_record  # noqa: E402
from run_reviewed_pilot import native_samples, soil_predicates  # noqa: E402

CRS = "EPSG:26917"
RESOLUTION = 20

HSTORE_RE = re.compile(r'"((?:[^"\\]|\\.)*)"=>"((?:[^"\\]|\\.)*)"')

OSM_EXCLUDED_LANDUSE = frozenset({
    "residential", "commercial", "retail", "industrial", "institutional",
    "civic_admin", "education", "religious", "quarry", "landfill",
    "construction", "cemetery", "grave_yard", "military", "railway",
    "garages", "depot", "allotments", "recreation_ground", "village_green",
    "winter_sports", "fairground", "port", "harbour",
})
OSM_EXCLUDED_LEISURE = frozenset({
    "park", "golf_course", "pitch", "stadium", "sports_centre", "playground",
    "track", "marina", "camp_site", "caravan_site", "resort", "water_park",
    "dog_park", "garden", "horse_riding", "nature_reserve", "swimming_pool",
    "ice_rink", "miniature_golf", "beach_resort",
})
OSM_EXCLUDED_AMENITY = frozenset({
    "school", "college", "university", "kindergarten", "hospital", "clinic",
    "nursing_home", "social_facility", "parking", "parking_space",
    "bus_station", "ferry_terminal", "prison", "fire_station", "police",
    "courthouse", "townhall", "place_of_worship", "community_centre",
    "arts_centre", "events_venue", "marketplace", "research_institute",
    "wastewater_plant", "water_works", "recycling", "grave_yard", "fuel",
    "car_wash", "vehicle_inspection", "animal_shelter", "animal_boarding",
})
OSM_EXCLUDED_TOURISM = frozenset({
    "camp_site", "caravan_site", "theme_park", "zoo", "resort", "hotel",
    "motel", "chalet", "guest_house", "museum", "attraction",
})
OSM_EXCLUDED_MAN_MADE = frozenset({
    "wastewater_plant", "water_works", "works", "storage_tank",
    "tailings_pond", "pier", "breakwater", "groyne", "spoils_heap",
})
OSM_MAJOR_HIGHWAYS = frozenset({
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
})
OSM_LOCAL_ROADS = frozenset({
    "secondary", "secondary_link", "tertiary", "tertiary_link",
    "unclassified", "residential", "living_street", "service", "road",
})
OSM_ACTIVE_RAIL = frozenset({
    "rail", "light_rail", "subway", "narrow_gauge",
})

STUDY_PRESETS = {
    "huntsville": {
        "study_id": "huntsville-100km2-osm-v1",
        "name": "Huntsville · OSM + Realistic Clearances",
        "node_prefix": "HV",
        "bounds": (634678.1519879013, 5015789.110317766, 644678.1519879013, 5025789.110317766),
        "vector_manifest": "data/screening/manifests/huntsville_footprint_vectors.json",
        "preparation_manifest": "data/screening/prepared/huntsville_footprint_comparison/preparation.json",
        "raster_manifest": "data/screening/manifests/huntsville_rasters.json",
        "infrastructure": "data/screening/raw/2026-11-27/huntsville_infrastructure",
        "crown_policy_audit": "data/screening/raw/2026-11-27/huntsville_infrastructure/Crown Policy Audit.json",
        "old_screening_run": "outputs/screening/2026-11-27-huntsville-100km2-02",
        "old_clustering_run": "outputs/clustering/2026-11-27-huntsville-100km2-02",
        "use_odb_archive": False,  # Already merged in huntsville_footprint_vectors.json
    },
    "wellington_dufferin": {
        "study_id": "wellington-dufferin-osm-v1",
        "name": "Wellington–Dufferin · OSM + Realistic Clearances",
        "node_prefix": "WD",
        "bounds": (520000.0, 4839000.0, 580000.0, 4905000.0),
        "vector_manifest": "data/screening/manifests/vectors.json",
        "preparation_manifest": "data/screening/prepared/wellington_dufferin/preparation.json",
        "raster_manifest": "data/screening/manifests/rasters.json",
        "infrastructure": "data/screening/raw/2026-11-27/reviewed_infrastructure",
        "crown_policy_audit": None,
        "old_screening_run": "outputs/screening/2026-11-27-wellington-dufferin-reviewed-02",
        "old_clustering_run": "outputs/clustering/2026-11-27-wellington-dufferin-reviewed-02",
        "use_odb_archive": True,  # Supplement LIO buildings with StatCan ODB v3 + OSM
    },
}

# Explicit reason bit catalogs (<= 64 bits per channel)
EXCLUSION_CATALOG = [
    ("unwilling_municipality", "Directly listed unwilling municipality (Sept 2025 WCO): wind exclusion", ("wind",)),
    ("dense_built_up", "Settlement boundary (StatCan 2021 Pop. Centre / LIO Built-Up / OSM settlement)", ("wind", "solar")),
    ("osm_occupied_landuse", "OpenStreetMap occupied land use (residential, commercial, industrial, park, golf, quarry, school, cemetery)", ("wind", "solar")),
    ("aafc_developed", "AAFC 2025 satellite Urban / Developed or Greenhouse land cover (codes 34, 35)", ("wind", "solar")),
    ("building_clearance_solar_50m", "Mapped building footprint + 50 m yard/property clearance (ODB + LIO + OSM)", ("solar",)),
    ("building_setback_wind_550m", "Mapped building footprint + 550 m O. Reg. 359/09 noise setback proxy (ODB + LIO + OSM)", ("wind",)),
    ("highway_railway_corridor_50m", "Major highway or active railway + 50 m ROW corridor (ORN + OSM)", ("wind", "solar")),
    ("local_road_corridor_20m", "Physical local/secondary/service road + 20 m ROW corridor (ORN + OSM)", ("wind", "solar")),
    ("airport_footprint", "Mapped airport/aerodrome/runway grounds (LIO + OSM; 0 m blanket outward buffer)", ("wind", "solar")),
    ("energy_grid_footprint", "Existing substation, power plant, wind turbine (100 m), or HV transmission ROW (30 m)", ("wind", "solar")),
    ("water", "Mapped waterbody or river polygon (OHN + OSM + AAFC + Soil W)", ("wind", "solar")),
    ("wetlands", "Mapped wetland footprint (OHN + OSM + AAFC)", ("wind", "solar")),
    ("forest_woodland", "Mapped forest or woodland footprint (AAFC + OSM)", ("wind", "solar")),
    ("protected", "Protected area, provincial park, or conservation reserve (CPCAD + LIO)", ("wind", "solar")),
    ("ansi", "Area of Natural and Scientific Interest (LIO)", ("wind", "solar")),
    ("natural_heritage", "Provincial Natural Heritage System (LIO)", ("wind", "solar")),
    ("specialty_crops", "Specialty crop area (GGH + Greenbelt)", ("wind", "solar")),
    ("prime_agricultural_area", "Prime agricultural area: ground-mounted solar exclusion", ("solar",)),
    ("candidate_agricultural_area", "Candidate agricultural area: ground-mounted solar exclusion", ("solar",)),
    ("soil_classes_1_3", "CLI Soil Capability Classes 1–3 (after mixed-polygon exception)", ("wind", "solar")),
    ("reserve", "First Nation reserve boundary: study exclusion", ("wind", "solar")),
    ("crown_prohibition_wind", "Verified Crown land policy prohibition for wind", ("wind",)),
    ("crown_prohibition_solar", "Verified Crown land policy prohibition for solar", ("solar",)),
]

REVIEW_CATALOG = [
    ("streams", "Mapped watercourse: crossing and riparian setback review", "review"),
    ("soil_missing", "Missing or unclassified CLI soil rating: site review", "review"),
    ("soil_organic", "Organic soil component retained as context", "review"),
    ("soil_mixed", "Mixed CLI Classes 1–3 and 4–7 polygon: site soil survey needed", "review"),
    ("landcover_missing", "Missing/unclassified land cover pixel: site review", "review"),
    ("crown_policy_unresolved", "Crown policy area requires tenure and policy check", "review"),
    ("aviation_review", "NAV CANADA / Transport Canada obstacle & glare review required", "review"),
    ("slope_review", "Terrain slope engineering review required", "review"),
    ("open_cover", "Grassland, shrubland, or bare cover: habitat/occupancy review", "review"),
    ("agriculture_review", "Agricultural designation & municipal planning review", "review"),
    ("below_minimum_patch_area", "Passed exclusions, but contiguous patch is below minimum utility threshold (Solar < 5 ha / Wind < 25 ha)", "unresolved"),
]


def parse_hstore(val: object) -> dict[str, str]:
    if not isinstance(val, str) or not val:
        return {}
    return {k.replace('\\"', '"'): v.replace('\\"', '"') for k, v in HSTORE_RE.findall(val)}


def clean_geoms(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    if gdf.empty:
        return gdf
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    if gdf.empty:
        return gdf
    bad = ~gdf.geometry.is_valid
    if bad.any():
        gdf.loc[bad, "geometry"] = shapely.make_valid(gdf.loc[bad].geometry.array)
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    return gdf.reset_index(drop=True)


def extract_osm_categories(osm_path: Path, halo_26917: shapely.Geometry) -> dict[str, gpd.GeoDataFrame]:
    """Read OSM multipolygons, lines, and points via GDAL's native OSM driver."""
    halo_wgs84 = transform_bounds(CRS, "EPSG:4326", *halo_26917.bounds, densify_pts=51)

    mp = clean_geoms(pyogrio.read_dataframe(osm_path, layer="multipolygons", bbox=halo_wgs84).to_crs(CRS))
    mp = mp[mp.intersects(halo_26917)].reset_index(drop=True)
    mp_tags = [parse_hstore(v) for v in mp.get("other_tags", pd.Series([None] * len(mp)))]

    ln = clean_geoms(pyogrio.read_dataframe(osm_path, layer="lines", bbox=halo_wgs84).to_crs(CRS))
    ln = ln[ln.intersects(halo_26917)].reset_index(drop=True)
    ln_tags = [parse_hstore(v) for v in ln.get("other_tags", pd.Series([None] * len(ln)))]

    pt = clean_geoms(pyogrio.read_dataframe(osm_path, layer="points", bbox=halo_wgs84).to_crs(CRS))
    pt = pt[pt.intersects(halo_26917)].reset_index(drop=True)
    pt_tags = [parse_hstore(v) for v in pt.get("other_tags", pd.Series([None] * len(pt)))]

    def col_str(df: gpd.GeoDataFrame, name: str, fallback_tags: list[dict[str, str]]) -> list[str]:
        if name in df.columns:
            return [
                str(v).strip().lower() if v is not None and str(v) != "None" and not pd.isna(v)
                else fallback_tags[i].get(name, "").strip().lower()
                for i, v in enumerate(df[name])
            ]
        return [t.get(name, "").strip().lower() for t in fallback_tags]

    landuse = col_str(mp, "landuse", mp_tags)
    leisure = col_str(mp, "leisure", mp_tags)
    amenity = col_str(mp, "amenity", mp_tags)
    tourism = col_str(mp, "tourism", mp_tags)
    man_made = col_str(mp, "man_made", mp_tags)
    military = col_str(mp, "military", mp_tags)
    building = col_str(mp, "building", mp_tags)
    aeroway_mp = col_str(mp, "aeroway", mp_tags)
    natural_mp = col_str(mp, "natural", mp_tags)
    place_mp = col_str(mp, "place", mp_tags)
    waterway_mp = col_str(mp, "waterway", mp_tags)
    power_mp = [t.get("power", "").strip().lower() for t in mp_tags]

    occ_mask = np.array([
        (lu in OSM_EXCLUDED_LANDUSE)
        or (le in OSM_EXCLUDED_LEISURE)
        or (am in OSM_EXCLUDED_AMENITY)
        or (to in OSM_EXCLUDED_TOURISM)
        or (mm in OSM_EXCLUDED_MAN_MADE)
        or bool(mi and mi != "no")
        for lu, le, am, to, mm, mi in zip(landuse, leisure, amenity, tourism, man_made, military)
    ], dtype=bool)

    settlement_mask = np.array([
        pl in {"city", "town", "village", "suburb", "quarter", "neighbourhood"}
        for pl in place_mp
    ], dtype=bool)

    bldg_mask = np.array([bool(b and b != "no") for b in building], dtype=bool)
    aero_mp_mask = np.array([bool(a and a != "no") for a in aeroway_mp], dtype=bool)
    water_mp_mask = np.array([
        na == "water" or ww == "riverbank" or lu in {"reservoir", "basin"}
        for na, ww, lu in zip(natural_mp, waterway_mp, landuse)
    ], dtype=bool)
    wetland_mp_mask = np.array([na == "wetland" for na in natural_mp], dtype=bool)
    wood_mp_mask = np.array([lu == "forest" or na == "wood" for lu, na in zip(landuse, natural_mp)], dtype=bool)
    power_mp_mask = np.array([
        pw in {"substation", "plant", "converter", "compensator", "switchgear", "generator"}
        for pw in power_mp
    ], dtype=bool)

    # Lines: highways, railways, aeroway runways/taxiways, power lines
    highway_ln = col_str(ln, "highway", ln_tags)
    railway_ln = [t.get("railway", "").strip().lower() for t in ln_tags]
    aeroway_ln = col_str(ln, "aeroway", ln_tags)
    power_ln = [t.get("power", "").strip().lower() for t in ln_tags]
    voltage_ln = [t.get("voltage", "").strip() for t in ln_tags]

    major_hw_rail_mask = np.array([
        (hw in OSM_MAJOR_HIGHWAYS) or (rw in OSM_ACTIVE_RAIL)
        for hw, rw in zip(highway_ln, railway_ln)
    ], dtype=bool)
    local_road_mask = np.array([hw in OSM_LOCAL_ROADS for hw in highway_ln], dtype=bool)
    aero_ln_mask = np.array([ae in {"runway", "taxiway"} for ae in aeroway_ln], dtype=bool)
    power_ln_mask = np.array([pw in {"line", "cable"} for pw in power_ln], dtype=bool)

    # Points: wind turbines, substations without polygons, helipads
    power_pt = [t.get("power", "").strip().lower() for t in pt_tags]
    gen_src_pt = [t.get("generator:source", "").strip().lower() for t in pt_tags]
    mm_pt = col_str(pt, "man_made", pt_tags)
    aero_pt = col_str(pt, "aeroway", pt_tags)

    wind_pt_mask = np.array([
        mm == "wind_turbine" or (pw == "generator" and gs == "wind")
        for mm, pw, gs in zip(mm_pt, power_pt, gen_src_pt)
    ], dtype=bool)
    substation_pt_mask = np.array([pw == "substation" for pw in power_pt], dtype=bool)
    helipad_pt_mask = np.array([ae == "helipad" for ae in aero_pt], dtype=bool)

    power_lines_gdf = ln[power_ln_mask].copy()
    if len(power_lines_gdf):
        power_lines_gdf["osm_voltage"] = [voltage_ln[i] for i in np.flatnonzero(power_ln_mask)]

    return {
        "occupied_landuse": mp[occ_mask].copy(),
        "settlement_places": mp[settlement_mask].copy(),
        "buildings": mp[bldg_mask].copy(),
        "aeroway_polygons": mp[aero_mp_mask].copy(),
        "water_polygons": mp[water_mp_mask].copy(),
        "wetland_polygons": mp[wetland_mp_mask].copy(),
        "wood_polygons": mp[wood_mp_mask].copy(),
        "power_polygons": mp[power_mp_mask].copy(),
        "major_highways_rail": ln[major_hw_rail_mask].copy(),
        "local_roads": ln[local_road_mask].copy(),
        "aeroway_lines": ln[aero_ln_mask].copy(),
        "power_lines": power_lines_gdf,
        "wind_turbines_points": pt[wind_pt_mask].copy(),
        "substation_points": pt[substation_pt_mask].copy(),
        "helipad_points": pt[helipad_pt_mask].copy(),
    }


def load_odb_buildings_in_halo(halo_26917: shapely.Geometry, inputs_log: dict) -> gpd.GeoDataFrame:
    odb_manifest = read_json(DATA / "manifests/additional_buildings.json")
    frames = []
    for part in odb_manifest["parts"]:
        for rec in part["gpkg_files"]:
            path = owned(rec["path"])
            inputs_log[relative(path)] = {"sha256": rec["sha256"], "role": f"StatCan ODB v3 {part['id']}"}
            for layer in rec["layers"]:
                info = pyogrio.read_info(path, layer=layer["name"])
                q_bbox = transform_bounds(CRS, info["crs"], *halo_26917.bounds, densify_pts=51)
                df = pyogrio.read_dataframe(path, layer=layer["name"], bbox=q_bbox).to_crs(CRS)
                df = clean_geoms(df[df.intersects(halo_26917)])
                if len(df):
                    frames.append(df[["geometry"]])
    if not frames:
        return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=CRS)
    return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs=CRS)


def burn_geoms(geoms, shape: tuple[int, int], transform, buffer_m: float = 0.0) -> np.ndarray:
    if len(geoms) == 0:
        return np.zeros(shape, dtype=bool)
    arr = np.asarray(geoms, dtype=object)
    if buffer_m > 0:
        arr = shapely.buffer(arr, buffer_m, quad_segs=16)
    return rasterize(
        ((g, 1) for g in arr if g is not None and not g.is_empty),
        out_shape=shape,
        transform=transform,
        all_touched=(buffer_m == 0.0),
        dtype="uint8",
    ).astype(bool)


def run_study(
    study_key: str,
    output_dir: Path,
    min_solar_ha: float = 5.0,
    min_wind_ha: float = 25.0,
    solar_bldg_buffer_m: float = 50.0,
    wind_bldg_buffer_m: float = 550.0,
    highway_rail_buffer_m: float = 50.0,
    local_road_buffer_m: float = 20.0,
) -> dict:
    preset = STUDY_PRESETS[study_key]
    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"Output folder already exists (runs are immutable): {output_dir}")
    output_dir.mkdir(parents=True)

    before_map = check_map_unchanged()
    bounds = tuple(float(v) for v in preset["bounds"])
    width = int(round((bounds[2] - bounds[0]) / RESOLUTION))
    height = int(round((bounds[3] - bounds[1]) / RESOLUTION))
    shape = (height, width)
    transform = from_origin(bounds[0], bounds[3], RESOLUTION, RESOLUTION)
    domain_box = box(*bounds)
    halo_box = box(bounds[0] - 1000.0, bounds[1] - 1000.0, bounds[2] + 1000.0, bounds[3] + 1000.0)

    inputs_log: dict = {}

    def admit(p: str | Path, expected: str | None = None, role: str = "") -> Path:
        full = owned(p)
        rel = relative(full)
        if rel not in inputs_log:
            actual = sha256(full)
            if expected and actual != expected:
                raise ValueError(f"SHA-256 mismatch on {rel}")
            inputs_log[rel] = {"sha256": actual, "bytes": full.stat().st_size, "role": role}
        return full

    osm_manifest_path = admit("data/screening/manifests/osm_pilots_2026-11-28.json", role="OSM + StatCan manifest")
    osm_manifest = read_json(osm_manifest_path)
    osm_study = osm_manifest["studies"][study_key]
    osm_xml_path = admit(osm_study["osm_xml"], osm_study["sha256"], role=f"Raw Overpass OSM XML ({study_key})")
    pop_path = admit(
        osm_manifest["statcan_population_centres_2021"]["path"],
        osm_manifest["statcan_population_centres_2021"]["sha256"],
        role="StatCan 2021 Ontario Population Centres",
    )

    print(f"[{study_key}] Parsing OpenStreetMap layers from {osm_xml_path.name} ...", flush=True)
    osm = extract_osm_categories(osm_xml_path, halo_box)
    for k, df in osm.items():
        print(f"  OSM {k}: {len(df):,} features", flush=True)

    # Save extracted OSM substations + HV lines into run folder for downstream clustering grid-distance use
    osm_grid_gpkg = output_dir / "osm_power_context.gpkg"
    if len(osm["power_polygons"]):
        pyogrio.write_dataframe(osm["power_polygons"][["geometry"]], osm_grid_gpkg, layer="power_polygons", driver="GPKG")
    if len(osm["power_lines"]):
        cols = [c for c in ("osm_voltage", "geometry") if c in osm["power_lines"].columns]
        pyogrio.write_dataframe(osm["power_lines"][cols], osm_grid_gpkg, layer="power_lines", driver="GPKG")

    prepared = read_json(admit(preset["preparation_manifest"], role="Prepared vector manifest"))["layers"]
    sources = read_json(admit(preset["vector_manifest"], role="Vector source manifest"))["layers"]
    additional = read_json(admit("data/screening/manifests/additional_sources.json", role="Additional Ontario archives"))["layers"]
    rasters = read_json(admit(preset["raster_manifest"], role="Raster source manifest"))["layers"]

    def read_prepared_layer(key: str, clip_geom: shapely.Geometry = domain_box, full: bool = False) -> gpd.GeoDataFrame:
        rec = (sources if full else prepared)[key]
        p = admit(rec.get("path") or rec["geojson"], rec["sha256"], role=f"Layer {key}")
        df = pyogrio.read_dataframe(p).to_crs(CRS)
        return clean_geoms(df[df.intersects(clip_geom)])

    def read_native_additional(key: str, clip_geom: shapely.Geometry = domain_box, where: str | None = None) -> gpd.GeoDataFrame:
        rec = additional[key]
        src = source_record(key, rec)
        q_bbox = transform_bounds(CRS, src["crs"], *clip_geom.bounds, densify_pts=31)
        df = pyogrio.read_dataframe(src["path"], layer=src["layer"], bbox=q_bbox, where=where).to_crs(CRS)
        return clean_geoms(df[df.intersects(clip_geom)])

    masks: dict[str, np.ndarray] = {}
    flags: dict[str, np.ndarray] = {}
    evidence_summary: dict[str, dict] = {}

    def record_mask(name: str, arr: np.ndarray, channel: str = "exclusion", note: str = "") -> None:
        target = masks if channel == "exclusion" else flags
        target[name] = target.get(name, np.zeros(shape, dtype=bool)) | arr
        px = int(np.count_nonzero(target[name]))
        evidence_summary[name] = {
            "channel": channel,
            "pixels": px,
            "area_km2": round(px * (RESOLUTION ** 2) / 1e6, 4),
            "note": note,
        }

    # 1. Settlements + OSM occupied landuse
    pop_gdf = clean_geoms(pyogrio.read_dataframe(pop_path).to_crs(CRS))
    pop_gdf = pop_gdf[pop_gdf.intersects(domain_box)]
    lio_built = read_prepared_layer("built_up")
    # Note: Never use OSM place=town/city polygons! In Ontario, entire rural
    # municipalities ("Town of Huntsville", "Town of Mono", "Town of Erin") carry
    # place=town on their 500+ km² administrative boundary relations. True urban
    # settlements are captured by StatCan 2021 Population Centres + LIO Built-Up +
    # OSM landuse=residential/commercial/industrial/retail + AAFC Developed cover.
    dense_geoms = pd.concat(
        [lio_built[["geometry"]], pop_gdf[["geometry"]]],
        ignore_index=True,
    )
    record_mask(
        "dense_built_up",
        burn_geoms(dense_geoms.geometry.array, shape, transform),
        note=f"LIO built_up ({len(lio_built)}) + StatCan 2021 Pop Centres ({len(pop_gdf)})",
    )
    record_mask(
        "osm_occupied_landuse",
        burn_geoms(osm["occupied_landuse"].geometry.array, shape, transform),
        note=f"OSM occupied landuse/leisure/amenity/tourism/man_made polygons ({len(osm['occupied_landuse']):,} features)",
    )

    # 2. AAFC 2025 Land cover (including Urban/Developed codes 34 & 35!)
    crop_rec = rasters["crop_cover"]
    crop_path = admit(crop_rec["raster"], crop_rec["sha256"], role="AAFC 2025 Crop & Land Cover")
    lookup_path = admit(crop_rec["class_lookup"]["file"], crop_rec["class_lookup"]["sha256"], role="AAFC lookup")
    valid_codes = {int(r["Code"]) for r in csv.DictReader(lookup_path.open(encoding="cp1252"))}
    cover = native_samples(crop_path, bounds=bounds, crs=CRS, resolution=RESOLUTION, shape=shape)
    record_mask("aafc_developed", np.isin(cover, [34, 35]), note="AAFC 2025 codes 34 (Urban/Developed) and 35 (Greenhouses)")
    record_mask(
        "forest_woodland",
        np.isin(cover, [200, 210, 220, 230]) | burn_geoms(osm["wood_polygons"].geometry.array, shape, transform),
        note="AAFC woodland (200-230) unioned with OSM forest/wood polygons",
    )
    record_mask(
        "water",
        np.isin(cover, [20])
        | burn_geoms(read_native_additional("water").geometry.array, shape, transform)
        | burn_geoms(osm["water_polygons"].geometry.array, shape, transform),
        note="OHN waterbodies + OSM water/riverbank + AAFC water (20)",
    )
    record_mask(
        "wetlands",
        np.isin(cover, [80, 85])
        | burn_geoms(read_native_additional("wetlands").geometry.array, shape, transform)
        | burn_geoms(osm["wetland_polygons"].geometry.array, shape, transform),
        note="OHN wetlands + OSM wetlands + AAFC wetlands/peatland (80, 85)",
    )
    record_mask("landcover_missing", ~np.isin(cover, list(valid_codes - {0, 10})), channel="review")
    record_mask("open_cover", np.isin(cover, [30, 50, 60, 110]), channel="review")
    del cover

    # 3. Protected, ANSI, Natural Heritage, Specialty Crops, Reserves
    prot_geoms = pd.concat([
        read_native_additional("protected")[["geometry"]],
        read_native_additional("provincial_parks")[["geometry"]],
        read_native_additional("conservation_reserves")[["geometry"]],
    ], ignore_index=True)
    record_mask("protected", burn_geoms(prot_geoms.geometry.array, shape, transform))
    for key in ("ansi", "natural_heritage", "specialty_crops", "reserve"):
        record_mask(key, burn_geoms(read_prepared_layer(key).geometry.array, shape, transform))

    # 4. Unwilling Wind Host Municipalities (Wind only)
    municipal = read_prepared_layer("municipal")
    wco = read_json(admit("data/public_sources/wco-september-2025.json", role="Sept 2025 WCO unwilling host list"))
    listed_ids = {
        str(e["official_boundary_match"]["id"])
        for e in wco["entries"]
        if e.get("official_boundary_match") and e["official_boundary_match"]["tier"] != "Upper Tier Municipality"
    }
    mun_ids = municipal.MUNID.astype(str).str.replace(r"\.0$", "", regex=True)
    record_mask("unwilling_municipality", burn_geoms(municipal[mun_ids.isin(listed_ids)].geometry.array, shape, transform))

    # 5. Agricultural Land Base & CLI Soils
    agri = read_prepared_layer("agricultural_land_base")
    if len(agri) and "Identification" in agri.columns:
        record_mask("prime_agricultural_area", burn_geoms(agri[agri.Identification == "Prime Agricultural Area"].geometry.array, shape, transform))
        record_mask("candidate_agricultural_area", burn_geoms(agri[agri.Identification == "Candidate Area"].geometry.array, shape, transform))
        record_mask("specialty_crops", burn_geoms(agri[agri.Identification == "Specialty Crop Area"].geometry.array, shape, transform))
        record_mask("agriculture_review", masks.get("prime_agricultural_area", np.zeros(shape, bool)) | masks.get("candidate_agricultural_area", np.zeros(shape, bool)), channel="review")
    else:
        record_mask("agriculture_review", np.ones(shape, dtype=bool), channel="review", note="Outside GGH agricultural land base scope")

    soil = read_prepared_layer("soil_cli")
    if len(soil):
        sp = soil_predicates(soil)
        record_mask("soil_classes_1_3", burn_geoms(soil[sp["excluded"]].geometry.array, shape, transform))
        record_mask("soil_mixed", burn_geoms(soil[sp["mixed"]].geometry.array, shape, transform), channel="review")
        record_mask("soil_organic", burn_geoms(soil[sp["organic"]].geometry.array, shape, transform), channel="review")
        soil_cov = burn_geoms(soil.geometry.array, shape, transform)
        record_mask("soil_missing", burn_geoms(soil[sp["missing"]].geometry.array, shape, transform) | (~soil_cov), channel="review")
        if sp["water"].any():
            record_mask("water", burn_geoms(soil[sp["water"]].geometry.array, shape, transform))
    else:
        record_mask("soil_missing", np.ones(shape, dtype=bool), channel="review", note="No local soil survey polygons")

    # 6. Unified Buildings + Realistic Clearances (50 m Solar / 550 m Wind)
    lio_bldg = read_prepared_layer("buildings", clip_geom=halo_box)
    bldg_parts = [lio_bldg[["geometry"]], osm["buildings"][["geometry"]]]
    if preset["use_odb_archive"]:
        print(f"[{study_key}] Extracting StatCan ODB v3 building footprints in halo ...", flush=True)
        odb_bldg = load_odb_buildings_in_halo(halo_box, inputs_log)
        print(f"  StatCan ODB v3 buildings in halo: {len(odb_bldg):,}", flush=True)
        bldg_parts.append(odb_bldg[["geometry"]])
    all_bldg = pd.concat(bldg_parts, ignore_index=True)
    print(f"[{study_key}] Buffering {len(all_bldg):,} combined building footprints (Solar {solar_bldg_buffer_m}m / Wind {wind_bldg_buffer_m}m) ...", flush=True)
    record_mask(
        "building_clearance_solar_50m",
        burn_geoms(all_bldg.geometry.array, shape, transform, buffer_m=solar_bldg_buffer_m),
        note=f"{len(all_bldg):,} combined ODB+LIO+OSM buildings buffered by {solar_bldg_buffer_m:g} m",
    )
    record_mask(
        "building_setback_wind_550m",
        burn_geoms(all_bldg.geometry.array, shape, transform, buffer_m=wind_bldg_buffer_m),
        note=f"{len(all_bldg):,} combined ODB+LIO+OSM buildings buffered by {wind_bldg_buffer_m:g} m (O. Reg. 359/09 proxy)",
    )

    # 7. Unified Roads & Active Railways (50 m Major Highway/Rail / 20 m Local Road)
    infra_manifest = read_json(admit(Path(preset["infrastructure"]) / "infrastructure_manifest.json", role="Infrastructure manifest"))
    orn_major_path = admit(infra_manifest["major_highways"]["derived"]["path"], infra_manifest["major_highways"]["derived"]["sha256"], role="ORN major highways")
    orn_major = clean_geoms(pyogrio.read_dataframe(orn_major_path).to_crs(CRS))
    orn_major = orn_major[orn_major.intersects(halo_box)]
    major_corridors = pd.concat([orn_major[["geometry"]], osm["major_highways_rail"][["geometry"]]], ignore_index=True)
    record_mask(
        "highway_railway_corridor_50m",
        burn_geoms(major_corridors.geometry.array, shape, transform, buffer_m=highway_rail_buffer_m),
        note=f"ORN major highways ({len(orn_major)}) + OSM major highways/active railways ({len(osm['major_highways_rail'])}) buffered by {highway_rail_buffer_m:g} m",
    )

    orn_all = read_native_additional("roads", clip_geom=halo_box, where="ROAD_ELEMENT_TYPE = 'ROAD ELEMENT'")
    local_corridors = pd.concat([orn_all[["geometry"]], osm["local_roads"][["geometry"]]], ignore_index=True)
    record_mask(
        "local_road_corridor_20m",
        burn_geoms(local_corridors.geometry.array, shape, transform, buffer_m=local_road_buffer_m),
        note=f"ORN physical roads ({len(orn_all):,}) + OSM roads ({len(osm['local_roads']):,}) buffered by {local_road_buffer_m:g} m",
    )

    # 8. Airport grounds only (0 m outward blanket circle)
    lio_airports = read_prepared_layer("airports", clip_geom=halo_box, full=True)
    aero_polys = pd.concat([lio_airports[["geometry"]], osm["aeroway_polygons"][["geometry"]]], ignore_index=True)
    aero_mask = (
        burn_geoms(aero_polys.geometry.array, shape, transform, buffer_m=0.0)
        | burn_geoms(osm["aeroway_lines"].geometry.array, shape, transform, buffer_m=30.0)
        | burn_geoms(osm["helipad_points"].geometry.array, shape, transform, buffer_m=30.0)
    )
    record_mask("airport_footprint", aero_mask, note="LIO airports + OSM aerodromes/runways/helipads (0 m blanket outward buffer)")
    record_mask("aviation_review", np.ones(shape, dtype=bool), channel="review")

    # 9. Energy & Grid Equipment / ROWs
    canvec_st_path = admit(infra_manifest["canvec_stations"]["derived"]["path"], infra_manifest["canvec_stations"]["derived"]["sha256"], role="CanVec stations")
    canvec_st = clean_geoms(pyogrio.read_dataframe(canvec_st_path).to_crs(CRS))
    canvec_st = canvec_st[canvec_st.intersects(halo_box)]
    lio_turb = read_prepared_layer("wind_turbines", clip_geom=halo_box)
    lio_sites = read_prepared_layer("hydro_sites", clip_geom=halo_box)
    lio_lines = read_prepared_layer("hydro_lines", clip_geom=halo_box)
    for col in ("CLASS_SUBTYPE", "HYDRO_LINE_TYPE", "FEATURE_TYPE", "TYPE"):
        if col in lio_lines.columns:
            lio_lines = lio_lines[~lio_lines[col].astype(str).str.contains("Submerged", case=False)]

    grid_mask = (
        burn_geoms(pd.concat([canvec_st[["geometry"]], osm["power_polygons"][["geometry"]]], ignore_index=True).geometry.array, shape, transform, buffer_m=0.0)
        | burn_geoms(pd.concat([lio_turb[["geometry"]], osm["wind_turbines_points"][["geometry"]]], ignore_index=True).geometry.array, shape, transform, buffer_m=100.0)
        | burn_geoms(pd.concat([lio_sites[["geometry"]], osm["substation_points"][["geometry"]]], ignore_index=True).geometry.array, shape, transform, buffer_m=40.0)
        | burn_geoms(pd.concat([lio_lines[["geometry"]], osm["power_lines"][["geometry"]]], ignore_index=True).geometry.array, shape, transform, buffer_m=30.0)
    )
    record_mask("energy_grid_footprint", grid_mask, note="Substations, plants, wind turbines (100 m), and HV transmission ROWs (30 m)")

    # 10. Streams, Slope, & Crown Land
    record_mask("streams", burn_geoms(read_prepared_layer("streams").geometry.array, shape, transform), channel="review")
    record_mask("slope_review", np.ones(shape, dtype=bool), channel="review")
    crown = read_prepared_layer("crown")
    record_mask("crown_policy_unresolved", burn_geoms(crown.geometry.array, shape, transform), channel="review")
    if preset["crown_policy_audit"]:
        audit = read_json(admit(preset["crown_policy_audit"], role="Crown policy audit"))
        for tech in ("wind", "solar"):
            ex_ids = {str(r["policy_ident"]) for r in audit["records"] if r.get(f"verified_{tech}_prohibition") is True}
            if ex_ids and len(crown):
                record_mask(f"crown_prohibition_{tech}", burn_geoms(crown[crown.POLICY_IDENT.astype(str).isin(ex_ids)].geometry.array, shape, transform))

    # Build catalog metadata
    catalog: dict[str, dict] = {}
    for bit, (key, label_txt, techs) in enumerate(EXCLUSION_CATALOG):
        catalog[key] = {
            "bit": bit, "bitmask": str(1 << bit), "channel": "exclusion",
            "state": "excluded", "label": label_txt, "technologies": list(techs),
        }
    for bit, (key, label_txt, state) in enumerate(REVIEW_CATALOG):
        catalog[key] = {
            "bit": bit, "bitmask": str(1 << bit), "channel": "review",
            "state": state, "label": label_txt, "technologies": ["wind", "solar"],
        }

    def write_tif(name: str, arr: np.ndarray, nodata: int = 0) -> None:
        with rasterio.open(
            output_dir / name, "w", driver="GTiff", width=width, height=height, count=1,
            crs=CRS, transform=transform, dtype=arr.dtype, nodata=nodata,
            compress="deflate", tiled=True, blockxsize=256, blockysize=256,
        ) as ds:
            ds.write(arr, 1)

    counts: dict[str, dict] = {}
    min_ha_by_tech = {"solar": min_solar_ha, "wind": min_wind_ha}

    for tech in ("wind", "solar"):
        status = np.full(shape, 3, dtype="uint8")
        ex_bits = np.zeros(shape, dtype="uint64")
        rev_bits = np.zeros(shape, dtype="uint64")
        ex_counts: dict[str, int] = {}
        rev_counts: dict[str, int] = {}

        for key, label_txt, techs in EXCLUSION_CATALOG:
            bit = catalog[key]["bit"]
            if key in masks and tech in techs:
                sel = masks[key]
                ex_counts[key] = int(np.count_nonzero(sel))
                ex_bits[sel] |= np.uint64(1 << bit)
                status[sel] = 1
            else:
                ex_counts[key] = 0

        for key, label_txt, state in REVIEW_CATALOG:
            if key == "below_minimum_patch_area":
                continue
            bit = catalog[key]["bit"]
            if key in flags:
                sel = flags[key]
                rev_counts[key] = int(np.count_nonzero(sel))
                rev_bits[sel] |= np.uint64(1 << bit)
            else:
                rev_counts[key] = 0

        # Apply continuous 4-connected minimum contiguous patch filter across full study window!
        min_ha = min_ha_by_tech[tech]
        min_pixels = int(round((min_ha * 10_000.0) / (RESOLUTION ** 2)))
        raw_green_px = int(np.count_nonzero(status == 3))
        comp_labels, n_comp = nd_label(status == 3)
        if n_comp > 0 and min_pixels > 1:
            comp_sizes = np.bincount(comp_labels.ravel(), minlength=n_comp + 1)
            too_small_ids = np.flatnonzero((comp_sizes > 0) & (comp_sizes < min_pixels))
            small_mask = np.isin(comp_labels, too_small_ids)
        else:
            small_mask = np.zeros(shape, dtype=bool)

        small_bit = catalog["below_minimum_patch_area"]["bit"]
        rev_bits[small_mask] |= np.uint64(1 << small_bit)
        rev_counts["below_minimum_patch_area"] = int(np.count_nonzero(small_mask))
        status[small_mask] = 2  # Amber = sub-threshold open sliver (< min_ha), excluded from REZ clustering

        retained_labels, retained_patches = nd_label(status == 3)
        write_tif(f"{tech}_status.tif", status)
        write_tif(f"{tech}_exclusions.tif", ex_bits)
        write_tif(f"{tech}_reviews.tif", rev_bits)
        write_tif(f"{tech}_patches.tif", retained_labels.astype("int32"))

        px_km2 = (RESOLUTION ** 2) / 1e6
        counts[tech] = {
            "domain": int(height * width),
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
            f"[{study_key} · {tech.upper()}] Raw open: {counts[tech]['raw_potential_before_min_patch_km2']:.2f} km² -> "
            f"Filtered slivers (<{min_ha:g} ha): {counts[tech]['sub_threshold_sliver_km2']:.2f} km² -> "
            f"Retained viable: {counts[tech]['retained_potential_km2']:.2f} km² across {retained_patches} patches",
            flush=True,
        )

    # Save explicit study config for downstream table/clustering compatibility
    study_cfg = {
        "schema_version": 1,
        "study_id": preset["study_id"],
        "name": preset["name"],
        "node_prefix": preset["node_prefix"],
        "crs": CRS,
        "bounds": list(bounds),
        "cell_size_m": 1000,
        "sample_m": RESOLUTION,
        "vector_manifest": preset["vector_manifest"],
        "preparation_manifest": preset["preparation_manifest"],
        "raster_manifest": preset["raster_manifest"],
        "infrastructure": preset["infrastructure"],
        "old_screening_run": preset["old_screening_run"],
        "old_clustering_run": preset["old_clustering_run"],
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
        "public_sources_only": True,
        "mode": "osm_hybrid_reviewed_screen_no_scores",
        "study_key": study_key,
        "study_name": preset["name"],
        "study_config": relative(output_dir / "Study Config.json"),
        "osm_rules": study_cfg["osm_rules"],
        "grid": {
            "crs": CRS,
            "bounds": list(bounds),
            "resolution_m": RESOLUTION,
            "width": width,
            "height": height,
            "transform": list(transform)[:6],
        },
        "counts": counts,
        "files": files,
        "map_protection": after_map,
    }
    write_json(output_dir / "run.json", run_record)
    return run_record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", choices=sorted(STUDY_PRESETS), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-solar-ha", type=float, default=5.0)
    parser.add_argument("--min-wind-ha", type=float, default=25.0)
    args = parser.parse_args()
    run_study(
        study_key=args.study,
        output_dir=args.output,
        min_solar_ha=args.min_solar_ha,
        min_wind_ha=args.min_wind_ha,
    )


if __name__ == "__main__":
    main()
