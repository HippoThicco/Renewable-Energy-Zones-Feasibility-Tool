"""Build a standalone, real-time interactive Exclusion Sensitivity Explorer
(`outputs/screening/2026-11-30-exclusion-explorer/Exclusion Sensitivity Explorer.html`)
backed by lossless 24-bit EPSG:3857 RGBA exclusion bitmask PNGs covering:
1. All of Ontario (default, 986,005 km² at 250 m / ~857 m Web Mercator, 14 consolidated layers)
2. Central Shield (Parry Sound - Pembroke - North Bay - Orillia, ~131 m, 11 layers + Slope)
3. Southwestern Ontario (16 counties / 105 municipalities, ~230 m, 11 layers + Slope)

Every consolidated layer links directly to its verified official online dataset(s).
Reads ONLY local saved screening rasters/manifests and performs zero network calls.
"""
from __future__ import annotations

import base64
from io import BytesIO
import json
import math
from pathlib import Path
import re
import sys

from branca.element import Element
import folium
import numpy as np
import pandas as pd
from PIL import Image
import pyogrio
from pyproj import Transformer
import rasterio
from rasterio.features import rasterize
from rasterio.warp import Resampling, calculate_default_transform, reproject
import shapely
from shapely.geometry import mapping

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools/screening"))

from build_map import carto_browser_key, data_url  # noqa: E402
from common import check_map_unchanged, read_json, relative, utc_now, write_json  # noqa: E402

CRS_UTM = "EPSG:26917"
CRS_ALBERS = "EPSG:10820"
CRS_3857 = "EPSG:3857"
CRS_WGS84 = "EPSG:4326"
OUT_DIR = ROOT / "outputs/screening/2026-11-30-exclusion-explorer"
WCO_PATH = ROOT / "data/public_sources/wco-september-2025.json"
MAX_DIM_REGIONAL = 1800
MAX_DIM_ONTARIO = 2200

URLS = {
    "aafc": ("AAFC Annual Crop Inventory", "https://open.canada.ca/data/en/dataset/89073037-d2fc-4a6d-9ce9-f0b1bcb48745"),
    "nrcan_lc": ("NRCan Land Cover 2020", "https://open.canada.ca/data/en/dataset/ee1580ab-a23d-4f86-a09b-79763677eb47"),
    "ohn_water": ("OHN Waterbody", "https://data.ontario.ca/en/dataset/ontario-hydro-network-waterbody"),
    "ohn_stream": ("OHN Watercourse", "https://data.ontario.ca/en/dataset/ontario-hydro-network-watercourse"),
    "wetlands": ("Ontario Wetlands (LIO)", "https://data.ontario.ca/en/dataset/wetlands"),
    "cpcad": ("CPCAD Protected Areas", "https://open.canada.ca/data/en/dataset/6c343726-1e92-451a-876a-76e17d398a1c"),
    "parks": ("Ontario Provincial Parks", "https://open.canada.ca/data/en/dataset/f04ea1cf-0821-4d65-8613-8dabfd1e94de"),
    "ansi": ("ANSI", "https://data.ontario.ca/en/dataset/areas-of-natural-and-scientific-interest"),
    "nhs": ("Natural Heritage System", "https://data.ontario.ca/en/dataset/natural-heritage-system-areas"),
    "built_up": ("LIO Built-Up Areas", "https://data.ontario.ca/en/dataset/built-up-area"),
    "pop_centres": ("StatCan Pop Centres", "https://www12.statcan.gc.ca/census-recensement/2021/geo/sip-pis/boundary-limit/index2021-eng.cfm?year=21"),
    "odb": ("StatCan Open Database of Buildings", "https://www.statcan.gc.ca/en/lode/databases/odb"),
    "lio_bldg": ("LIO Building to Scale", "https://data.ontario.ca/en/dataset/building-to-scale"),
    "osm": ("OpenStreetMap", "https://www.openstreetmap.org/copyright"),
    "ggh_ag": ("GGH Agricultural Land Base", "https://www.arcgis.com/home/item.html?id=dcd2ec8a0da34f3fae280103a46b6a63"),
    "spec_crops": ("Greenbelt Specialty Crops", "https://data.ontario.ca/en/dataset/greenbelt-specialty-crop-areas"),
    "omafa_prime": ("OMAFA Prime Agricultural Areas", "https://www.ontario.ca/page/prime-agricultural-areas"),
    "cli_soil": ("OMAFA CLI Soils Map", "https://ws.lioservices.lrc.gov.on.ca/arcgis4/rest/services/AIA/AIA_Map/MapServer/29"),
    "munis": ("Ontario Municipal Boundaries", "https://data.ontario.ca/en/dataset/lower-tier-and-single-tier-municipal-boundaries"),
    "wco": ("Wind Concerns Ontario (Sept 2025)", "https://www.windconcernsontario.ca/wp-content/uploads/2025/09/Unwilling-Hosts-September-2025.pdf"),
    "reserve": ("Ontario First Nation Reserves", "https://open.canada.ca/data/en/dataset/80e642cc-c153-4b6d-9b10-92f4d4aaff4e"),
    "clupa_page": ("Crown Land Use Policy Atlas", "https://www.ontario.ca/page/crown-land-use-policy-atlas"),
    "clupa_data": ("CLUPA Dataset", "https://data.ontario.ca/en/dataset/crown-land-use-policy-area-provincial"),
    "orn": ("Ontario Road Network", "https://data.ontario.ca/en/dataset/ontario-road-network-road-net-element"),
    "airports": ("Ontario Airports", "https://data.ontario.ca/en/dataset/official-airports"),
    "hydro_lines": ("Utility Lines", "https://open.canada.ca/data/en/dataset/f8e9fedb-a014-402a-ae16-679fa2c4f92a"),
    "hydro_sites": ("Utility Sites", "https://data.ontario.ca/en/dataset/utility-site"),
    "mrdem": ("NRCan MRDEM 30 m", "https://open.canada.ca/data/en/dataset/18752265-bda3-498c-a4ba-9dfe68cb98da"),
}


def _links(*keys: str) -> list[dict]:
    return [{"label": URLS[k][0], "url": URLS[k][1]} for k in keys]


GROUP_ORDER = [
    ("nature", "Nature & Environment"),
    ("people", "People, Towns & Buildings"),
    ("land", "Farmland, Municipalities & Crown Policy"),
    ("infra", "Infrastructure, Aviation & Grid"),
]

ONTARIO_LAYER_CATALOG: list[dict] = [
    {"bit": 0, "key": "forest", "group": "nature", "label": "Forest & Boreal Woodland (≥50%)", "note": "Cells where forest / boreal woodland covers ≥50% of area", "links": _links("aafc", "nrcan_lc")},
    {"bit": 1, "key": "water", "group": "nature", "label": "Lakes, Rivers & Streams", "note": "OHN waterbodies, mapped streams & ≥25% water cover", "links": _links("ohn_water", "ohn_stream", "nrcan_lc")},
    {"bit": 2, "key": "wetlands", "group": "nature", "label": "Wetlands & Far North Peatlands", "note": "LIO mapped wetlands plus ≥50% wetland / peatland cover", "links": _links("wetlands", "nrcan_lc")},
    {"bit": 3, "key": "protected_nature", "group": "nature", "label": "Parks, Protected Areas & Natural Heritage", "note": "National/provincial parks, conservation reserves, ANSI & NHS", "links": _links("cpcad", "parks", "ansi", "nhs")},
    {"bit": 4, "key": "urban_buildings", "group": "people", "label": "Cities, Towns & Buildings (0 m)", "note": "LIO Built-Up urban boundaries, ≥50% urban/greenhouse & buildings", "links": _links("built_up", "odb", "lio_bldg")},
    {"bit": 5, "key": "wind_setback_550m", "group": "people", "label": "550 m Building Setback (Wind O. Reg. 359/09)", "note": "Province-wide 550 m receptor setback around mapped buildings", "links": _links("odb", "lio_bldg")},
    {"bit": 6, "key": "agriculture", "group": "land", "label": "Prime Farmland, GGH Ag & Specialty Crops", "note": "GGH Ag Land Base, Specialty Crops & ≥50% active cropland", "links": _links("ggh_ag", "spec_crops", "aafc")},
    {"bit": 7, "key": "unwilling_munis", "group": "land", "label": "Unwilling Wind Municipalities (WCO)", "note": "Wind-only non-willing municipal council list", "links": _links("munis", "wco")},
    {"bit": 8, "key": "reserves", "group": "land", "label": "First Nations Reserves", "note": "Federal & Indigenous reserve boundaries", "links": _links("reserve")},
    {"bit": 9, "key": "crown_restrictive", "group": "land", "label": "Restricted Crown Land (CLUPA No / Maybe)", "note": "Crown policy designations where renewables are No or conditional", "links": _links("clupa_page", "clupa_data")},
    {"bit": 10, "key": "crown_all", "group": "land", "label": "All Northern Crown Land (CLUPA Area)", "note": "Entire Crown Land Use Policy Atlas planning extent", "links": _links("clupa_page", "clupa_data")},
    {"bit": 11, "key": "infrastructure", "group": "infra", "label": "Roads, Airports & Existing Power Grid", "note": "Provincial roads, airport grounds, transmission lines & generation sites", "links": _links("orn", "airports", "hydro_lines", "hydro_sites")},
    {"bit": 12, "key": "airport_6km", "group": "infra", "label": "6 km Wind Airport Buffer (Review Proxy)", "note": "Broad aerodrome obstacle/radar review buffer around airports", "links": _links("airports")},
    {"bit": 13, "key": "far_from_grid_25km", "group": "infra", "label": "Remote From Power Grid (> 25 km)", "note": "Land farther than 25 km from mapped transmission lines or substations", "links": _links("hydro_lines", "hydro_sites")},
]

ONTARIO_MODES: dict = {
    "open": {
        "id": "open",
        "label": "Open Access",
        "subtitle": "Least restrictive",
        "wind": [1, 2, 3, 4, 8, 11],
        "solar": [1, 2, 3, 4, 8, 11],
        "desc": "Minimum hard constraints only: water, wetlands, parks/NHS, towns/buildings 0 m, reserves & infrastructure.",
    },
    "reference": {
        "id": "reference",
        "label": "Reference Access",
        "subtitle": "Standard practice",
        "wind": [1, 2, 3, 4, 5, 6, 7, 8, 9, 11],
        "solar": [1, 2, 3, 4, 6, 8, 9, 11],
        "desc": "Standard siting rules (keeps parks, farmland, WCO & 550 m setback for Wind, restricted Crown), without a blanket Forest ban.",
    },
    "limited": {
        "id": "limited",
        "label": "Limited Access",
        "subtitle": "Most restrictive",
        "wind": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11],
        "solar": [0, 1, 2, 3, 4, 6, 8, 9, 11],
        "desc": "Most restrictive: adds blanket Forest ≥50% hard exclusion on top of Reference constraints.",
    },
}

REGIONAL_LAYER_CATALOG: list[dict] = [
    {"bit": 0, "key": "forest", "group": "nature", "label": "Forest & Woodland", "note": "AAFC 2025 forest cover merged with OSM woodland polygons", "links": _links("aafc", "osm")},
    {"bit": 1, "key": "water", "group": "nature", "label": "Lakes, Rivers & Open Water", "note": "Ontario Hydro Network lakes/rivers merged with OSM water", "links": _links("ohn_water", "osm")},
    {"bit": 2, "key": "wetlands", "group": "nature", "label": "Wetlands", "note": "Provincially mapped LIO wetlands merged with OSM wetland polygons", "links": _links("wetlands", "osm")},
    {"bit": 3, "key": "protected_nature", "group": "nature", "label": "Parks, Protected Areas & Natural Heritage", "note": "CPCAD parks, Algonquin/conservation reserves, ANSI & NHS corridors", "links": _links("cpcad", "parks", "ansi", "nhs")},
    {"bit": 4, "key": "urban_buildings", "group": "people", "label": "Cities, Towns, Occupied Land & Buildings (0 m)", "note": "StatCan settlements, LIO Built-Up, OSM land use & physical building footprints", "links": _links("pop_centres", "built_up", "odb", "osm")},
    {"bit": 5, "key": "wind_setback_550m", "group": "people", "label": "550 m Building Setback (Wind O. Reg. 359/09)", "note": "Blanket 550 m receptor setback around combined ODB/LIO/OSM buildings", "links": _links("odb", "lio_bldg", "osm")},
    {"bit": 6, "key": "solar_clearance_50m", "group": "people", "label": "50 m Building Clearance (Solar)", "note": "50 m yard/property buffer around combined ODB/LIO/OSM buildings", "links": _links("odb", "lio_bldg", "osm")},
    {"bit": 7, "key": "agriculture", "group": "land", "label": "Prime Farmland & CLI Class 1–3 Soil", "note": "OMAFA CLI Class 1–3 soils plus GGH Prime & Candidate agricultural land", "links": _links("omafa_prime", "ggh_ag", "cli_soil")},
    {"bit": 8, "key": "unwilling_munis", "group": "land", "label": "Unwilling Wind Municipalities (WCO)", "note": "Direct-listed unwilling Wind hosts (Sept 2025)", "links": _links("munis", "wco")},
    {"bit": 9, "key": "reserves", "group": "land", "label": "First Nations Reserves", "note": "Indigenous reserve & settlement lands", "links": _links("reserve")},
    {"bit": 10, "key": "infrastructure", "group": "infra", "label": "Roads, Railways, Airports & Power Infrastructure", "note": "50 m highway/rail ROW, 20 m local roads, aeroways & existing grid sites", "links": _links("orn", "airports", "hydro_lines", "osm")},
    {"bit": 11, "key": "slope_gt_10deg", "group": "infra", "label": "Terrain Slope > 10°", "note": "Stricter terrain slope threshold derived from NRCan MRDEM 30 m", "isSlope": True, "links": _links("mrdem")},
    {"bit": 12, "key": "slope_gt_15deg", "group": "infra", "label": "Terrain Slope > 15°", "note": "Standard utility terrain slope threshold derived from NRCan MRDEM 30 m", "isSlope": True, "links": _links("mrdem")},
]

REGIONAL_MODES: dict = {
    "open": {
        "id": "open",
        "label": "Open Access",
        "subtitle": "Least restrictive",
        "wind": [1, 2, 3, 4, 9, 10],
        "solar": [1, 2, 3, 4, 9, 10],
        "desc": "Minimum hard constraints only: water, wetlands, parks/NHS, towns/buildings 0 m, reserves & infrastructure.",
    },
    "reference": {
        "id": "reference",
        "label": "Reference Access",
        "subtitle": "Standard practice",
        "wind": [1, 2, 3, 4, 5, 7, 8, 9, 10, 12],
        "solar": [1, 2, 3, 4, 6, 7, 9, 10, 12],
        "desc": "Standard siting rules plus NRCan MRDEM Slope > 15° cap, dropping the blanket Forest exclusion.",
    },
    "limited": {
        "id": "limited",
        "label": "Limited Access",
        "subtitle": "Most restrictive",
        "wind": [0, 1, 2, 3, 4, 5, 7, 8, 9, 10],
        "solar": [0, 1, 2, 3, 4, 6, 7, 9, 10],
        "desc": "Most restrictive strict 50 m baseline: excludes blanket Forest cover alongside all Reference agricultural, municipal & setback rules.",
    },
}

ONTARIO_CORRIDORS: list[dict] = [
    {"id": "all", "label": "Whole Province of Ontario (986,005 km²)", "bounds": None},
    {"id": "southern_on", "label": "Southern Ontario", "bounds": [[41.65, -83.2], [45.65, -74.3]]},
    {"id": "ggh", "label": "Golden Horseshoe / GTA", "bounds": [[42.85, -80.45], [44.65, -78.25]]},
    {"id": "sw_ontario", "label": "Southwestern Ontario", "bounds": [[41.65, -83.15], [45.25, -79.75]]},
    {"id": "eastern_on", "label": "Eastern Ontario / Ottawa Valley", "bounds": [[43.9, -77.6], [45.95, -74.3]]},
    {"id": "central_shield", "label": "Central Shield (Parry Sound – Pembroke)", "bounds": [[44.5, -80.2], [46.42, -76.95]]},
    {"id": "sudbury_nb_sault", "label": "Sudbury – North Bay – Sault", "bounds": [[45.8, -84.9], [47.2, -78.8]]},
    {"id": "timmins_clay_belt", "label": "Timmins – Clay Belt (Hwy 11)", "bounds": [[47.8, -83.0], [50.1, -79.5]]},
    {"id": "thunder_bay_kenora", "label": "Thunder Bay – Kenora (NW Ontario)", "bounds": [[48.0, -95.2], [50.4, -88.0]]},
    {"id": "far_north", "label": "Far North / Hudson Bay Lowlands", "bounds": [[50.5, -95.2], [56.9, -79.5]]},
]

REGIONAL_CONFIGS = [
    {
        "id": "central_shield",
        "name": "Central Shield (Parry Sound – Pembroke – North Bay – Orillia)",
        "shortName": "Central Shield (~131m)",
        "screenDir": ROOT / "outputs/screening/2026-11-29-central-shield-osm-01",
        "slopePath": ROOT / "data/screening/raw/2026-11-29/central_shield/mrdem30-slope-central-shield.tif",
        "boundaryPath": ROOT / "data/screening/prepared/central_shield/central_shield_boundary.gpkg",
        "subtitle": "High-res 50m study: 80 organized municipalities + 9,463 km² unorganized Shield/parks",
        "corridors": [
            {"id": "all", "label": "Whole Central Shield Box", "bounds": None},
            {"id": "parry_sound", "label": "Parry Sound – Seguin", "bounds": [[45.15, -80.25], [45.55, -79.55]]},
            {"id": "north_bay", "label": "North Bay – Powassan", "bounds": [[46.00, -79.75], [46.42, -79.10]]},
            {"id": "pembroke", "label": "Pembroke – Laurentian Valley", "bounds": [[45.55, -77.65], [46.00, -76.95]]},
            {"id": "orillia", "label": "Orillia – Muskoka", "bounds": [[44.52, -79.65], [45.15, -79.05]]},
            {"id": "algonquin", "label": "Algonquin Park Corridor", "bounds": [[45.30, -78.95], [46.05, -77.70]]},
            {"id": "bancroft", "label": "Bancroft – Carlow/Mayo", "bounds": [[44.90, -78.15], [45.45, -77.35]]},
        ],
    },
    {
        "id": "sw_ontario",
        "name": "Southwestern Ontario (16 Counties / 105 Municipalities)",
        "shortName": "SW Ontario (~230m)",
        "screenDir": ROOT / "outputs/screening/2026-11-29-sw-ontario-osm-01",
        "slopePath": ROOT / "data/screening/raw/2026-11-29/sw_ontario/mrdem30-slope-sw-ontario.tif",
        "boundaryPath": ROOT / "data/screening/prepared/sw_ontario/sw_ontario_boundary.gpkg",
        "subtitle": "High-res 50m study: 16 counties / 105 municipalities (37,974 km² land)",
        "corridors": [
            {"id": "all", "label": "Whole SW Ontario (16 Counties)", "bounds": None},
            {"id": "st_marys", "label": "Around St. Marys", "bounds": [[43.13, -81.32], [43.39, -80.96]]},
            {"id": "london", "label": "London – Woodstock", "bounds": [[42.82, -81.46], [43.22, -80.78]]},
            {"id": "vienna", "label": "Vienna & Port Burwell", "bounds": [[42.55, -80.96], [42.80, -80.64]]},
            {"id": "brantford", "label": "Around Brantford", "bounds": [[42.99, -80.45], [43.28, -80.07]]},
            {"id": "kw", "label": "Kitchener & Waterloo", "bounds": [[43.30, -80.70], [43.62, -80.28]]},
            {"id": "guelph", "label": "Around Guelph", "bounds": [[43.41, -80.43], [43.69, -80.07]]},
            {"id": "grey_bruce", "label": "Grey & Bruce Solar Belt", "bounds": [[44.00, -81.75], [45.28, -80.25]]},
        ],
    },
]


def round_coords(obj, decimals: int = 4):
    if isinstance(obj, list):
        return [round_coords(item, decimals) for item in obj]
    if isinstance(obj, tuple):
        return [round_coords(item, decimals) for item in obj]
    if isinstance(obj, float):
        v = round(obj, decimals)
        return 0.0 if v == -0.0 else v
    return obj


def geom_to_wgs84(geom, transformer: Transformer):
    """Vectorized coordinate reprojection via Shapely 2.x transform."""
    def _tr(coords):
        x, y = transformer.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y]) if coords.shape[1] == 2 else np.column_stack([x, y, coords[:, 2]])
    return shapely.transform(geom, _tr)


def encode_bitmask_to_3857_png(
    packed_src: np.ndarray,
    dom_src: np.ndarray,
    src_transform,
    src_crs,
    src_width: int,
    src_height: int,
    src_bounds,
    max_dim: int,
    slope_src_info: dict | None = None,
) -> dict:
    """Reproject a uint32 bitmask + domain mask to EPSG:3857 and encode lossless RGBA PNG."""
    _, w0, h0 = calculate_default_transform(src_crs, CRS_3857, src_width, src_height, *src_bounds)
    scale = max(w0, h0) / float(max_dim)
    dst_w = max(1, int(round(w0 / scale)))
    dst_h = max(1, int(round(h0 / scale)))
    dst_transform, dst_w, dst_h = calculate_default_transform(
        src_crs, CRS_3857, src_width, src_height, *src_bounds, dst_width=dst_w, dst_height=dst_h
    )

    packed_3857 = np.zeros((dst_h, dst_w), dtype=np.uint32)
    dom_3857 = np.zeros((dst_h, dst_w), dtype=np.uint8)

    reproject(
        source=packed_src.astype(np.uint32),
        destination=packed_3857,
        src_transform=src_transform,
        src_crs=src_crs,
        dst_transform=dst_transform,
        dst_crs=CRS_3857,
        resampling=Resampling.nearest,
    )
    reproject(
        source=dom_src.astype(np.uint8),
        destination=dom_3857,
        src_transform=src_transform,
        src_crs=src_crs,
        dst_transform=dst_transform,
        dst_crs=CRS_3857,
        resampling=Resampling.nearest,
    )

    if slope_src_info is not None:
        bit_gt10, bit_gt15 = slope_src_info["slope_bits"]
        slope_3857 = np.full((dst_h, dst_w), np.nan, dtype=np.float32)
        with rasterio.open(slope_src_info["path"]) as sl:
            reproject(
                source=rasterio.band(sl, 1),
                destination=slope_3857,
                src_transform=sl.transform,
                src_crs=sl.crs,
                dst_transform=dst_transform,
                dst_crs=CRS_3857,
                resampling=Resampling.bilinear,
            )
        slope_valid = np.isfinite(slope_3857)
        packed_3857 |= ((slope_valid & (slope_3857 > 10.0)).astype(np.uint32) << np.uint32(bit_gt10))
        packed_3857 |= ((slope_valid & (slope_3857 > 15.0)).astype(np.uint32) << np.uint32(bit_gt15))

    dom_bool = dom_3857 > 0
    packed_3857 = np.where(dom_bool, packed_3857, np.uint32(0))

    rgba = np.zeros((dst_h, dst_w, 4), dtype=np.uint8)
    rgba[..., 0] = (packed_3857 & np.uint32(0xFF)).astype(np.uint8)
    rgba[..., 1] = ((packed_3857 >> np.uint32(8)) & np.uint32(0xFF)).astype(np.uint8)
    rgba[..., 2] = ((packed_3857 >> np.uint32(16)) & np.uint32(0xFF)).astype(np.uint8)
    rgba[..., 3] = np.where(dom_bool, 255, 0).astype(np.uint8)

    alpha_vals = {int(v) for v in np.unique(rgba[..., 3])}
    if not alpha_vals <= {0, 255}:
        raise RuntimeError(f"Expected strictly binary {{0, 255}} alpha, got {alpha_vals}")

    buf = BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()
    png_data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")

    xmin_3857 = float(dst_transform.c)
    ymax_3857 = float(dst_transform.f)
    xmax_3857 = xmin_3857 + dst_w * float(dst_transform.a)
    ymin_3857 = ymax_3857 + dst_h * float(dst_transform.e)
    ys = ymax_3857 + (np.arange(dst_h, dtype=np.float64) + 0.5) * float(dst_transform.e)
    lats = 2.0 * np.arctan(np.exp(ys / 6378137.0)) - math.pi / 2.0
    row_area_km2 = ((abs(float(dst_transform.a)) * np.cos(lats)) * (abs(float(dst_transform.e)) * np.cos(lats))) / 1e6

    tr_3857_to_wgs = Transformer.from_crs(CRS_3857, CRS_WGS84, always_xy=True)
    w_lon, s_lat = tr_3857_to_wgs.transform(xmin_3857, ymin_3857)
    e_lon, n_lat = tr_3857_to_wgs.transform(xmax_3857, ymax_3857)
    mid_lat = 0.5 * (s_lat + n_lat)
    ground_res_m = round(float(abs(dst_transform.a) * math.cos(math.radians(mid_lat))), 1)
    domain_km2 = float((dom_bool.sum(axis=1) * row_area_km2).sum())

    return {
        "image": png_data_url,
        "png_bytes": len(png_bytes),
        "width": dst_w,
        "height": dst_h,
        "groundResM": ground_res_m,
        "bounds3857": [round(xmin_3857, 2), round(ymin_3857, 2), round(xmax_3857, 2), round(ymax_3857, 2)],
        "boundsWGS84": [[round(s_lat, 5), round(w_lon, 5)], [round(n_lat, 5), round(e_lon, 5)]],
        "rowAreaKm2": [round(float(v), 8) for v in row_area_km2],
        "domainAreaKm2": round(domain_km2, 2),
        "packed3857": packed_3857,
        "domBool": dom_bool,
        "rowAreas": row_area_km2,
    }


def build_municipalities_geojson(
    munis_df,
    src_crs: str,
    wco_listed_ids: dict[str, dict],
    simplify_tol_m: float,
    coord_decimals: int,
) -> tuple[dict, int]:
    """Group municipalities by MUNID, simplify in metric CRS, and output WGS84 GeoJSON with bbox."""
    munis_metric = munis_df.to_crs(src_crs)
    munis_metric["mid_str"] = munis_metric["MUNID"].astype(str).str.replace(r"\.0$", "", regex=True)
    tr_to_wgs = Transformer.from_crs(src_crs, CRS_WGS84, always_xy=True)

    features = []
    unwilling_count = 0
    for mid, grp in munis_metric.groupby("mid_str", sort=True):
        raw_g = shapely.union_all(grp.geometry.array)
        sg = raw_g.simplify(simplify_tol_m, preserve_topology=True)
        if sg is None or sg.is_empty:
            sg = raw_g
        if not sg.is_valid:
            sg = shapely.make_valid(sg)
        gw = geom_to_wgs84(sg, tr_to_wgs)
        geom_json = mapping(gw)
        geom_json["coordinates"] = round_coords(geom_json["coordinates"], coord_decimals)
        m_name = str(grp.iloc[0]["MUNICIPAL_NAME"])
        up_raw = grp.iloc[0].get("UPPER_TIER_MUNICIPALITY")
        up_name = str(up_raw) if up_raw and str(up_raw) != "None" and not pd.isna(up_raw) else m_name
        is_unw = mid in wco_listed_ids
        if is_unw:
            unwilling_count += 1
        features.append({
            "type": "Feature",
            "geometry": geom_json,
            "properties": {
                "n": m_name,
                "u": up_name,
                "w": is_unw,
                "bb": [round(float(v), coord_decimals) for v in gw.bounds],
            },
        })
    return {"type": "FeatureCollection", "features": features}, unwilling_count


def build_ontario_all_payload(wco_listed_ids: dict[str, dict]) -> tuple[dict, dict]:
    """Assemble province-wide 14-bit consolidated Ontario payload from 250 m EPSG:10820 rasters."""
    prep = ROOT / "data/screening/prepared/ontario_siting"
    with rasterio.open(prep / "ontario_mask.tif") as om:
        dom = om.read(2) > 0
        src_crs = om.crs
        src_tf = om.transform
        src_w, src_h = om.width, om.height
        src_bounds = om.bounds

    def _read1(rel_path: str) -> np.ndarray:
        with rasterio.open(prep / rel_path) as s:
            return s.read(1) > 0

    with rasterio.open(prep / "landcover_extension_merged_fractions.tif") as fr:
        f_water = np.nan_to_num(fr.read(4))
        f_wet = np.nan_to_num(fr.read(6))
        f_for = np.nan_to_num(fr.read(7))
        f_ag = np.nan_to_num(fr.read(9))
        f_urb = np.nan_to_num(fr.read(10))
        f_gh = np.nan_to_num(fr.read(11))

    hl_albers = pyogrio.read_dataframe(ROOT / "data/snapshots/hydro_lines.geojson").to_crs(CRS_ALBERS)
    hs_albers = pyogrio.read_dataframe(ROOT / "data/snapshots/hydro_sites.geojson").to_crs(CRS_ALBERS)
    geoms_25 = [g for g in list(hl_albers.geometry) + list(hs_albers.geometry) if g is not None and not g.is_empty]
    buf25 = [(shapely.buffer(g, 25000.0, quad_segs=8), 1) for g in geoms_25]
    near_grid = rasterize(buf25, out_shape=(src_h, src_w), transform=src_tf, fill=0, dtype="uint8") > 0
    far_grid = ~near_grid

    bits_map = {
        0: f_for >= 0.5,
        1: _read1("vectors/water.tif") | (f_water >= 0.25) | _read1("vectors/streams.tif"),
        2: _read1("vectors/wetlands.tif") | (f_wet >= 0.5),
        3: _read1("regional_v3_vectors/protected.tif") | _read1("vectors/ansi.tif") | _read1("vectors/natural_heritage.tif"),
        4: _read1("vectors/built_up.tif") | (f_urb >= 0.5) | (f_gh >= 0.5) | _read1("regional_v3_vectors/odb_buildings.tif") | _read1("vectors/buildings.tif"),
        5: _read1("regional_v3_vectors/building_review550.tif"),
        6: _read1("regional_v3_vectors/agriculture_historic.tif") | _read1("vectors/specialty_crops.tif") | (f_ag >= 0.5),
        7: _read1("vectors/municipal.tif"),
        8: _read1("vectors/reserve.tif"),
        9: _read1("regional_v3_vectors/crown_restrictive_review_policy_v2.tif"),
        10: _read1("regional_v3_vectors/crown_context.tif"),
        11: (
            _read1("regional_v3_vectors/roads_physical_v2.tif")
            | _read1("vectors/airports.tif")
            | _read1("vectors/hydro_lines.tif")
            | _read1("vectors/hydro_sites.tif")
            | _read1("vectors/wind_turbines.tif")
            | _read1("vectors/clean_generation.tif")
        ),
        12: _read1("regional_v3_vectors/airports_wind_review6000.tif"),
        13: far_grid,
    }

    packed = np.zeros((src_h, src_w), dtype=np.uint32)
    for bit_idx, mask_arr in bits_map.items():
        packed |= mask_arr.astype(np.uint32) << np.uint32(bit_idx)

    enc = encode_bitmask_to_3857_png(
        packed_src=packed,
        dom_src=dom,
        src_transform=src_tf,
        src_crs=src_crs,
        src_width=src_w,
        src_height=src_h,
        src_bounds=src_bounds,
        max_dim=MAX_DIM_ONTARIO,
        slope_src_info=None,
    )

    native_km2 = float(dom.sum() * 0.0625)
    area_diff_pct = 100.0 * (enc["domainAreaKm2"] - native_km2) / native_km2

    layer_areas = {}
    for layer in ONTARIO_LAYER_CATALOG:
        m = (enc["packed3857"] & np.uint32(1 << layer["bit"])) != 0
        km2 = float(((enc["domBool"] & m).sum(axis=1) * enc["rowAreas"]).sum())
        layer_areas[str(layer["bit"])] = round(km2, 1)

    munis_df = pyogrio.read_dataframe(ROOT / "data/snapshots/ontario-municipalities-land.geojson")
    munis_fc, unwilling_count = build_municipalities_geojson(
        munis_df, CRS_ALBERS, wco_listed_ids, simplify_tol_m=800.0, coord_decimals=3
    )

    tr_albers_to_wgs = Transformer.from_crs(CRS_ALBERS, CRS_WGS84, always_xy=True)
    ont_df = pyogrio.read_dataframe(ROOT / "data/snapshots/ontario.geojson").to_crs(CRS_ALBERS)
    ont_poly = shapely.union_all(ont_df.geometry.array).simplify(1000.0, preserve_topology=True)
    ont_wgs = mapping(geom_to_wgs84(ont_poly, tr_albers_to_wgs))
    ont_wgs["coordinates"] = round_coords(ont_wgs["coordinates"], 3)
    study_box_fc = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": ont_wgs, "properties": {"name": "Province of Ontario"}}],
    }

    line_feats = []
    for _, row in hl_albers.iterrows():
        if row.geometry is None or row.geometry.is_empty:
            continue
        sg = row.geometry.simplify(500.0, preserve_topology=True)
        if sg is None or sg.is_empty:
            continue
        gj = mapping(geom_to_wgs84(sg, tr_albers_to_wgs))
        gj["coordinates"] = round_coords(gj["coordinates"], 3)
        line_feats.append({"type": "Feature", "geometry": gj, "properties": {"v": str(row.get("type") or "Hydro Line")}})

    sub_feats = []
    for _, row in hs_albers.iterrows():
        if row.geometry is None or row.geometry.is_empty:
            continue
        pt = geom_to_wgs84(row.geometry.centroid, tr_albers_to_wgs)
        pj = mapping(pt)
        pj["coordinates"] = round_coords(pj["coordinates"], 3)
        nm = str(row.get("source_description") or row.get("type") or "Hydro Site").strip()
        sub_feats.append({"type": "Feature", "geometry": pj, "properties": {"n": nm}})

    corridors = [
        {
            "id": corr["id"],
            "label": corr["label"],
            "bounds": corr["bounds"] if corr["bounds"] is not None else enc["boundsWGS84"],
        }
        for corr in ONTARIO_CORRIDORS
    ]

    region_payload = {
        "id": "ontario_all",
        "name": "All of Ontario (Province-Wide)",
        "shortName": "All Ontario (250m)",
        "subtitle": f"Province-wide 250 m Albers screen ({len(munis_fc['features'])} munis, {unwilling_count} WCO unwilling + Crown/Far North)",
        "hasSlopeSwitch": False,
        "slopeBits": None,
        "defaultModeId": "reference",
        "layers": ONTARIO_LAYER_CATALOG,
        "groups": GROUP_ORDER,
        "modes": ONTARIO_MODES,
        "image": enc["image"],
        "width": enc["width"],
        "height": enc["height"],
        "groundResM": enc["groundResM"],
        "bounds3857": enc["bounds3857"],
        "boundsWGS84": enc["boundsWGS84"],
        "rowAreaKm2": enc["rowAreaKm2"],
        "domainAreaKm2": enc["domainAreaKm2"],
        "nativeAreaKm2": round(native_km2, 2),
        "areaDiffPct": round(area_diff_pct, 3),
        "layerAreasKm2": layer_areas,
        "unwillingMunisCount": unwilling_count,
        "totalMunisCount": len(munis_fc["features"]),
        "corridors": corridors,
        "geojson": {
            "municipalities": munis_fc,
            "studyBox": study_box_fc,
            "powerLines": {"type": "FeatureCollection", "features": line_feats},
            "substations": {"type": "FeatureCollection", "features": sub_feats},
        },
    }

    diag = {
        "id": "ontario_all",
        "width": enc["width"],
        "height": enc["height"],
        "pixels": enc["width"] * enc["height"],
        "ground_res_m": enc["groundResM"],
        "png_bytes": enc["png_bytes"],
        "png_mb": round(enc["png_bytes"] / 1e6, 2),
        "domain_area_3857_km2": enc["domainAreaKm2"],
        "domain_area_native_km2": round(native_km2, 2),
        "area_diff_pct": round(area_diff_pct, 3),
        "municipalities_count": len(munis_fc["features"]),
        "unwilling_munis_count": unwilling_count,
        "power_lines_count": len(line_feats),
        "substations_count": len(sub_feats),
        "layers_count": len(ONTARIO_LAYER_CATALOG),
        "modes_count": 4,
    }
    return region_payload, diag


def build_regional_payload(region: dict, wco_listed_ids: dict[str, dict]) -> tuple[dict, dict]:
    screen_dir: Path = region["screenDir"]
    slope_path: Path = region["slopePath"]
    boundary_path: Path = region["boundaryPath"]

    cat = read_json(screen_dir / "Reason Catalog.json")
    study_cfg = read_json(screen_dir / "Study Config.json")

    def _b(key: str) -> int:
        return int(cat[key]["bit"])

    with (
        rasterio.open(screen_dir / "wind_exclusions.tif") as dw,
        rasterio.open(screen_dir / "solar_exclusions.tif") as ds,
        rasterio.open(screen_dir / "wind_status.tif") as sw,
        rasterio.open(screen_dir / "building_footprint_mask.tif") as bf,
    ):
        comb = (dw.read(1).astype(np.uint32) | ds.read(1).astype(np.uint32))
        dom = sw.read(1) > 0
        b0 = bf.read(1) > 0
        utm_transform = dw.transform
        utm_crs = dw.crs
        utm_w, utm_h = dw.width, dw.height
        utm_bounds = dw.bounds

        def _has(*keys: str) -> np.ndarray:
            mask_val = np.uint32(0)
            for k in keys:
                mask_val |= np.uint32(1 << _b(k))
            return (comb & mask_val) != 0

        packed_utm = np.zeros((utm_h, utm_w), dtype=np.uint32)
        groups_map = {
            0: _has("forest_woodland"),
            1: _has("water"),
            2: _has("wetlands"),
            3: _has("protected", "ansi", "natural_heritage"),
            4: _has("dense_built_up", "osm_occupied_landuse", "aafc_developed") | b0,
            5: _has("building_setback_wind_550m"),
            6: _has("building_clearance_solar_50m"),
            7: _has("soil_classes_1_3", "prime_agricultural_area", "candidate_agricultural_area"),
            8: _has("unwilling_municipality"),
            9: _has("reserve"),
            10: _has("highway_railway_corridor_50m", "local_road_corridor_20m", "airport_footprint", "energy_grid_footprint"),
        }
        for out_bit, arr in groups_map.items():
            packed_utm |= arr.astype(np.uint32) << np.uint32(out_bit)

    enc = encode_bitmask_to_3857_png(
        packed_src=packed_utm,
        dom_src=dom,
        src_transform=utm_transform,
        src_crs=utm_crs,
        src_width=utm_w,
        src_height=utm_h,
        src_bounds=utm_bounds,
        max_dim=MAX_DIM_REGIONAL,
        slope_src_info={"path": slope_path, "slope_bits": (11, 12)},
    )

    utm_domain_km2 = float(dom.sum() * 0.0025)
    area_diff_pct = 100.0 * (enc["domainAreaKm2"] - utm_domain_km2) / utm_domain_km2

    layer_areas = {}
    for layer in REGIONAL_LAYER_CATALOG:
        bit_mask = (enc["packed3857"] & np.uint32(1 << layer["bit"])) != 0
        km2 = float(((enc["domBool"] & bit_mask).sum(axis=1) * enc["rowAreas"]).sum())
        layer_areas[str(layer["bit"])] = round(km2, 2)

    munis_df = pyogrio.read_dataframe(boundary_path, layer="municipalities")
    munis_fc, unwilling_count = build_municipalities_geojson(
        munis_df, CRS_UTM, wco_listed_ids, simplify_tol_m=300.0, coord_decimals=4
    )

    tr_utm_to_wgs = Transformer.from_crs(CRS_UTM, CRS_WGS84, always_xy=True)
    bx = study_cfg["bounds"]
    box_utm = shapely.box(bx[0], bx[1], bx[2], bx[3])
    box_dense = shapely.segmentize(box_utm, 10000.0)
    box_wgs = mapping(geom_to_wgs84(box_dense, tr_utm_to_wgs))
    box_wgs["coordinates"] = round_coords(box_wgs["coordinates"], 4)
    study_box_fc = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": box_wgs, "properties": {"name": region["name"]}}],
    }

    power_gpkg = screen_dir / "osm_power_context.gpkg"
    line_feats = []
    sub_feats = []
    avail_layers = {name for name, _ in pyogrio.list_layers(power_gpkg)}
    if "power_lines" in avail_layers:
        pl = pyogrio.read_dataframe(power_gpkg, layer="power_lines").to_crs(CRS_UTM)
        for _, row in pl.iterrows():
            if row.geometry is None or row.geometry.is_empty:
                continue
            sg = row.geometry.simplify(200.0, preserve_topology=True)
            if sg is None or sg.is_empty:
                continue
            gj = mapping(geom_to_wgs84(sg, tr_utm_to_wgs))
            gj["coordinates"] = round_coords(gj["coordinates"], 4)
            v_str = str(row.get("osm_voltage") or "").strip()
            line_feats.append({"type": "Feature", "geometry": gj, "properties": {"v": v_str or "Transmission Line"}})

    if "substation_points" in avail_layers:
        sp = pyogrio.read_dataframe(power_gpkg, layer="substation_points").to_crs(CRS_UTM)
        for _, row in sp.iterrows():
            if row.geometry is None or row.geometry.is_empty:
                continue
            pt = geom_to_wgs84(row.geometry.centroid, tr_utm_to_wgs)
            pj = mapping(pt)
            pj["coordinates"] = round_coords(pj["coordinates"], 4)
            sub_feats.append({"type": "Feature", "geometry": pj, "properties": {"n": "OSM Substation Point"}})
    if "power_polygons" in avail_layers:
        pp = pyogrio.read_dataframe(power_gpkg, layer="power_polygons").to_crs(CRS_UTM)
        for _, row in pp.iterrows():
            if row.geometry is None or row.geometry.is_empty:
                continue
            pt = geom_to_wgs84(row.geometry.centroid, tr_utm_to_wgs)
            pj = mapping(pt)
            pj["coordinates"] = round_coords(pj["coordinates"], 4)
            nm = str(row.get("name") or "").strip() or "Substation Site"
            sub_feats.append({"type": "Feature", "geometry": pj, "properties": {"n": nm}})

    corridors = [
        {
            "id": corr["id"],
            "label": corr["label"],
            "bounds": corr["bounds"] if corr["bounds"] is not None else enc["boundsWGS84"],
        }
        for corr in region["corridors"]
    ]

    region_payload = {
        "id": region["id"],
        "name": region["name"],
        "shortName": region["shortName"],
        "subtitle": region["subtitle"],
        "hasSlopeSwitch": True,
        "slopeBits": {"gt10": 11, "gt15": 12},
        "defaultModeId": "reference",
        "layers": REGIONAL_LAYER_CATALOG,
        "groups": GROUP_ORDER,
        "modes": REGIONAL_MODES,
        "image": enc["image"],
        "width": enc["width"],
        "height": enc["height"],
        "groundResM": enc["groundResM"],
        "bounds3857": enc["bounds3857"],
        "boundsWGS84": enc["boundsWGS84"],
        "rowAreaKm2": enc["rowAreaKm2"],
        "domainAreaKm2": enc["domainAreaKm2"],
        "utm50mAreaKm2": round(utm_domain_km2, 2),
        "areaDiffPct": round(area_diff_pct, 3),
        "layerAreasKm2": layer_areas,
        "unwillingMunisCount": unwilling_count,
        "totalMunisCount": len(munis_fc["features"]),
        "corridors": corridors,
        "geojson": {
            "municipalities": munis_fc,
            "studyBox": study_box_fc,
            "powerLines": {"type": "FeatureCollection", "features": line_feats},
            "substations": {"type": "FeatureCollection", "features": sub_feats},
        },
    }

    diag = {
        "id": region["id"],
        "width": enc["width"],
        "height": enc["height"],
        "pixels": enc["width"] * enc["height"],
        "ground_res_m": enc["groundResM"],
        "png_bytes": enc["png_bytes"],
        "png_mb": round(enc["png_bytes"] / 1e6, 2),
        "domain_area_3857_km2": enc["domainAreaKm2"],
        "domain_area_utm50m_km2": round(utm_domain_km2, 2),
        "area_diff_pct": round(area_diff_pct, 3),
        "municipalities_count": len(munis_fc["features"]),
        "unwilling_munis_count": unwilling_count,
        "power_lines_count": len(line_feats),
        "substations_count": len(sub_feats),
        "layers_count": len(REGIONAL_LAYER_CATALOG),
        "modes_count": 4,
    }
    return region_payload, diag


CSS_STYLE = """
*{box-sizing:border-box}
html,body{margin:0;padding:0;height:100%;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#f1f5f9;color:#0f172a}
.wrap{display:flex;height:100vh;width:100vw;overflow:hidden}
aside{width:455px;max-width:44vw;min-width:340px;height:100vh;overflow-y:auto;background:#ffffff;border-right:1px solid #cbd5e1;padding:14px 16px 28px;display:flex;flex-direction:column;gap:12px}
main{flex:1;position:relative;height:100vh;background:#e2e8f0}
main>.folium-map{width:100%!important;height:100%!important}
h1{font-size:17px;margin:0;color:#0f172a;letter-spacing:-0.01em}
.sub{font-size:12px;color:#475569;margin:2px 0 0;line-height:1.4}
.card{background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;padding:10px 11px}
.section-head{display:flex;justify-content:space-between;align-items:center;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:#334155;margin-bottom:6px}
.seg-row{display:grid;grid-template-columns:repeat(3,1fr);gap:5px}
.seg-btn{border:1px solid #94a3b8;background:#fff;border-radius:6px;padding:6px 5px;font-size:11.5px;font-weight:600;color:#1e293b;cursor:pointer;text-align:center}
.seg-btn.active{background:#0f172a;color:#fff;border-color:#0f172a}
.stats-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px}
.stat-box{background:#fff;border:1px solid #e2e8f0;border-radius:6px;padding:7px 9px}
.stat-box.viable{border-left:4px solid #16a34a}
.stat-box.blocked{border-left:4px solid #dc2626}
.stat-lbl{font-size:11px;color:#64748b;font-weight:600}
.stat-val{font-size:17px;font-weight:800;color:#0f172a;margin-top:1px}
.stat-sub{font-size:11px;color:#475569}
.bar-track{height:10px;border-radius:999px;background:#dc2626;overflow:hidden;border:1px solid #cbd5e1}
.bar-viable{height:100%;background:#16a34a;width:0%;transition:width .12s ease}
.mw-row{display:flex;justify-content:space-between;align-items:center;gap:6px;margin-top:7px;font-size:11.5px;color:#334155}
.mw-row select{font-size:11px;padding:2px 5px;border:1px solid #94a3b8;border-radius:4px;background:#fff}
.presets{display:flex;flex-wrap:wrap;gap:5px}
.preset-btn{border:1px solid #cbd5e1;background:#f8fafc;color:#1e293b;font-size:11px;font-weight:600;border-radius:5px;padding:5px 8px;cursor:pointer}
.preset-btn:hover{background:#e2e8f0}
.preset-btn.active{background:#0f172a;color:#fff;border-color:#0f172a}
.tech-row{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-bottom:7px}
.modes-grid{display:grid;grid-template-columns:1fr 1fr;gap:6px}
.mode-btn{border:1px solid #cbd5e1;background:#fff;border-radius:6px;padding:7px 8px;cursor:pointer;text-align:left;display:flex;flex-direction:column;gap:1px;color:#0f172a}
.mode-btn:hover{background:#f1f5f9}
.mode-btn strong{font-size:12px;line-height:1.2}
.mode-btn span{font-size:10.5px;color:#64748b;line-height:1.2}
.mode-btn.active{background:#0f172a;border-color:#0f172a;color:#fff}
.mode-btn.active span{color:#cbd5e1}
.mode-desc{font-size:11px;color:#475569;margin-top:7px;line-height:1.35}
.custom-tools{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px;padding-top:7px;border-top:1px solid #e2e8f0}
.bneck-list{display:flex;flex-direction:column;gap:6px}
.bneck-row{background:#fff;border:1px solid #e2e8f0;border-radius:6px;padding:6px 8px}
.bneck-top{display:flex;justify-content:space-between;align-items:center;gap:6px;font-size:12px}
.bneck-name{font-weight:600;color:#0f172a;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bneck-km2{font-weight:700;color:#b45309;white-space:nowrap}
.bneck-bar-bg{height:5px;background:#fef3c7;border-radius:999px;margin:4px 0 5px;overflow:hidden}
.bneck-bar-fill{height:100%;background:#f59e0b;border-radius:999px}
.bneck-actions{display:flex;gap:5px;align-items:center;justify-content:flex-end}
.mini-btn{border:1px solid #cbd5e1;background:#f8fafc;color:#1e293b;font-size:10.5px;font-weight:600;border-radius:4px;padding:2px 7px;cursor:pointer}
.mini-btn:hover{background:#e2e8f0}
.mini-btn.spot-on{background:#f59e0b;border-color:#d97706;color:#fff}
.mini-btn.drop-btn{border-color:#fca5a5;background:#fef2f2;color:#b91c1c}
.mini-btn.drop-btn:hover{background:#fee2e2}
.group-details{border:1px solid #cbd5e1;border-radius:8px;background:#fff}
.group-details summary{padding:8px 10px;font-size:12.5px;font-weight:700;cursor:pointer;background:#f8fafc;border-radius:8px;display:flex;justify-content:space-between;align-items:center}
.group-body{padding:6px 10px 8px;display:flex;flex-direction:column;gap:7px}
.layer-row{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;padding:5px 0;border-top:1px solid #f1f5f9;font-size:12px}
.layer-row:first-child{border-top:none}
.layer-main{flex:1;min-width:0}
.layer-left{display:flex;align-items:flex-start;gap:6px}
.layer-left input{margin-top:2px;cursor:pointer}
.layer-title{font-weight:600;color:#0f172a;line-height:1.25;cursor:pointer}
.layer-sub{font-size:10.5px;color:#64748b;line-height:1.25;margin:2px 0 3px 20px}
.src-links{margin:2px 0 0 20px;display:flex;flex-wrap:wrap;gap:4px;align-items:center}
.src-links a{font-size:10.5px;color:#0369a1;text-decoration:none;background:#f0f9ff;border:1px solid #bae6fd;border-radius:4px;padding:1px 5px;line-height:1.35}
.src-links a:hover{background:#e0f2fe;text-decoration:underline}
.layer-right{display:flex;flex-direction:column;align-items:flex-end;gap:3px;flex-shrink:0}
.unlock-badge{font-size:10.5px;font-weight:700;padding:1px 6px;border-radius:999px;background:#fef3c7;color:#92400e;border:1px solid #fde68a}
.unlock-badge.zero{background:#f1f5f9;color:#64748b;border-color:#e2e8f0;font-weight:500}
.slope-box{border-top:1px solid #f1f5f9;padding-top:6px;font-size:12px}
.slope-opts{display:grid;grid-template-columns:1fr 1fr 1fr;gap:4px;margin-top:4px}
.src-dir-item{font-size:11.5px;border-top:1px solid #f1f5f9;padding:4px 0}
.src-dir-item:first-child{border-top:none}
.src-dir-item a{color:#0369a1;font-weight:600;text-decoration:none}
.src-dir-item a:hover{text-decoration:underline}
.src-dir-used{font-size:10.5px;color:#64748b}
.ctrl-grid{display:flex;flex-direction:column;gap:7px;font-size:12px}
.ctrl-grid select{width:100%;padding:5px 7px;border:1px solid #94a3b8;border-radius:5px;background:#fff;font-size:12px}
.chk-inline{display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer}
.pill{display:inline-block;font-size:10.5px;font-weight:600;padding:2px 6px;border-radius:999px;margin:2px 3px 2px 0}
.pill-red{background:#fee2e2;color:#991b1b;border:1px solid #fca5a5}
.pill-muted{background:#f1f5f9;color:#475569;border:1px solid #cbd5e1}
.pill-green{background:#dcfce7;color:#166534;border:1px solid #86efac}
.export-row{display:flex;gap:6px;margin-top:4px}
.primary-btn{flex:1;border:none;border-radius:6px;padding:7px 10px;background:#0f172a;color:#fff;font-size:12px;font-weight:600;cursor:pointer}
.primary-btn:hover{background:#1e293b}
textarea.export-box{width:100%;height:110px;font-family:ui-monospace,SFMono-Regular,monospace;font-size:11px;margin-top:6px;padding:6px;border:1px solid #cbd5e1;border-radius:6px;display:none}
.leaflet-image-layer.pixelated-mask{image-rendering:pixelated;image-rendering:crisp-edges}
.map-legend{position:absolute;bottom:18px;left:12px;z-index:500;background:rgba(255,255,255,0.94);border:1px solid #cbd5e1;border-radius:7px;padding:7px 10px;font-size:11px;box-shadow:0 1px 6px rgba(15,23,42,.12);display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.swatch{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:4px;vertical-align:middle}
#google-brand{position:absolute;bottom:14px;right:52px;z-index:500;pointer-events:none;opacity:.85}
#google-brand img{height:18px}
@media (max-width:900px){.wrap{flex-direction:column}aside{width:100%;max-width:100%;height:48vh;border-right:none;border-bottom:1px solid #cbd5e1}main{height:52vh}}
"""

EXPLORER_SCRIPT = r"""
(() => {
const D = __PAYLOAD__;
const mapEl = document.querySelector('.folium-map');
const map = window[mapEl?.id] || Object.values(window).find(v => v && typeof v.addLayer === 'function' && typeof v.latLngToLayerPoint === 'function');
if (!map) throw new Error('Leaflet map instance not found');

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeUrl = u => (/^https?:\/\/[^\s"'<>]+$/i.test(String(u || '')) ? String(u) : '');
const renderLinks = links => (links || []).map(x => {
  const href = safeUrl(x.url);
  return href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(x.label)} ↗</a>` : '';
}).filter(Boolean).join('');

const isLE = (() => {
  const b = new ArrayBuffer(4);
  new DataView(b).setUint32(0, 0x01020304, true);
  return new Uint8Array(b)[0] === 0x04;
})();
const packRGBA = isLE
  ? (r, g, b, a) => ((a << 24) | (b << 16) | (g << 8) | r) >>> 0
  : (r, g, b, a) => ((r << 24) | (g << 16) | (b << 8) | a) >>> 0;

const COLORS = {
  viable: packRGBA(22, 163, 74, 245),
  blocked: packRGBA(220, 38, 38, 225),
  blockedDim: packRGBA(185, 28, 28, 75),
  bottleneck1: packRGBA(245, 158, 11, 245),
  blockedMulti: packRGBA(127, 29, 29, 130),
  spotlight: packRGBA(250, 204, 21, 255),
};

const STORAGE_KEY = 'ontario_rez_explorer_custom_v1';
function loadSavedCustom() {
  const out = {};
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY) : null;
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        for (const [k, v] of Object.entries(parsed)) {
          if (Array.isArray(v)) out[k] = new Set(v.map(Number));
        }
      }
    }
  } catch {}
  return out;
}

const initRegion = D.regions[D.defaultRegionId];
const initMode = initRegion.defaultModeId || 'reference';
const initTech = 'wind';
const state = {
  regionId: D.defaultRegionId,
  modeId: initMode,
  tech: initTech,
  activeBits: new Set(initRegion.modes[initMode][initTech]),
  customBitsByRegion: loadSavedCustom(),
  displayMode: 'viable_blocked',
  spotlightBit: -1,
  opacity: 0.74,
  overlays: { munis: true, power: false, box: true },
  lastInspectLatLng: null,
};

function persistCustom() {
  try {
    if (typeof localStorage === 'undefined') return;
    const obj = {};
    for (const [k, s] of Object.entries(state.customBitsByRegion)) {
      obj[k] = Array.from(s).sort((a, b) => a - b);
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(obj));
  } catch {}
}

function getOrInitCustomBits(regionId) {
  if (!state.customBitsByRegion[regionId]) {
    const reg = D.regions[regionId];
    const seed = reg.modes.reference[state.tech] || [];
    state.customBitsByRegion[regionId] = new Set(seed);
  }
  return state.customBitsByRegion[regionId];
}

function saveCurrentAsCustom() {
  state.customBitsByRegion[state.regionId] = new Set(state.activeBits);
  persistCustom();
}

function syncActiveBitsFromState() {
  const reg = currentRegion();
  if (state.modeId === 'custom') {
    state.activeBits = new Set(getOrInitCustomBits(reg.id));
  } else {
    const m = reg.modes[state.modeId] || reg.modes.reference;
    state.activeBits = new Set(m[state.tech] || m.wind || []);
  }
  state.spotlightBit = -1;
}

const decodedRegions = new Map();
let bitmaskOverlay = null;
let muniLayer = null;
let powerLayer = null;
let boxLayer = null;
let inspectPin = null;
let lastResult = null;

function currentRegion() {
  return D.regions[state.regionId];
}

function layerMap(region) {
  return new Map(region.layers.map(l => [l.bit, l]));
}

if (typeof L !== 'undefined') {
  map.createPane('raster-mask'); map.getPane('raster-mask').style.zIndex = 345;
  map.createPane('vec-munis'); map.getPane('vec-munis').style.zIndex = 380;
  map.createPane('vec-box'); map.getPane('vec-box').style.zIndex = 390;
  map.createPane('vec-power'); map.getPane('vec-power').style.zIndex = 415;
  map.createPane('inspect-pin'); map.getPane('inspect-pin').style.zIndex = 460;
}

const CanvasBitmaskOverlay = (typeof L !== 'undefined' && L.ImageOverlay) ? L.ImageOverlay.extend({
  initialize(canvasEl, bounds, options) {
    this._canvas = canvasEl;
    L.ImageOverlay.prototype.initialize.call(this, '', bounds, options);
  },
  _initImage() {
    const el = this._image = this._canvas;
    L.DomUtil.addClass(el, 'leaflet-image-layer pixelated-mask');
    if (this._zoomAnimated) L.DomUtil.addClass(el, 'leaflet-zoom-animated');
    if (this.options.className) L.DomUtil.addClass(el, this.options.className);
    el.onselectstart = L.Util.falseFn;
    el.onmousemove = L.Util.falseFn;
    if (this.options.zIndex) this._updateZIndex();
  },
  setCanvas(canvasEl, bounds) {
    const changed = (canvasEl !== this._image);
    if (changed) {
      if (this._image && this._image.parentNode) {
        this._image.parentNode.replaceChild(canvasEl, this._image);
      }
      this._canvas = canvasEl;
      this._image = canvasEl;
      L.DomUtil.addClass(canvasEl, 'leaflet-image-layer pixelated-mask');
      if (this._zoomAnimated) L.DomUtil.addClass(canvasEl, 'leaflet-zoom-animated');
      canvasEl.onselectstart = L.Util.falseFn;
      canvasEl.onmousemove = L.Util.falseFn;
      this._updateOpacity();
      if (this.options.zIndex) this._updateZIndex();
      this.setBounds(bounds);
    }
  }
}) : null;

function getActiveMask() {
  let mask = 0;
  for (const b of state.activeBits) mask = (mask | (1 << b)) >>> 0;
  return mask >>> 0;
}

function getSlopeMode() {
  const reg = currentRegion();
  if (!reg.hasSlopeSwitch || !reg.slopeBits) return 'off';
  if (state.activeBits.has(reg.slopeBits.gt10)) return 'gt10';
  if (state.activeBits.has(reg.slopeBits.gt15)) return 'gt15';
  return 'off';
}

function computeWithMasks(masks, domain, rowAreaKm2, width, height, activeMask, spotlightBit, displayMode, outPixels32) {
  let viableKm2 = 0.0;
  let blockedKm2 = 0.0;
  let totalDomainKm2 = 0.0;
  const soleKm2 = new Float64Array(24);
  const am = activeMask >>> 0;
  const spotValid = spotlightBit >= 0 && ((am & (1 << spotlightBit)) !== 0);

  for (let y = 0; y < height; y++) {
    const rowA = rowAreaKm2[y];
    let idx = y * width;
    const end = idx + width;
    for (; idx < end; idx++) {
      if (!domain[idx]) {
        if (outPixels32) outPixels32[idx] = 0;
        continue;
      }
      totalDomainKm2 += rowA;
      const hits = (masks[idx] & am) >>> 0;
      if (hits === 0) {
        viableKm2 += rowA;
        if (outPixels32) outPixels32[idx] = COLORS.viable;
      } else {
        blockedKm2 += rowA;
        if ((hits & (hits - 1)) === 0) {
          const bitIdx = 31 - Math.clz32(hits);
          soleKm2[bitIdx] += rowA;
          if (outPixels32) {
            if (spotValid) {
              outPixels32[idx] = (bitIdx === spotlightBit) ? COLORS.spotlight : COLORS.blockedDim;
            } else if (displayMode === 'bottlenecks') {
              outPixels32[idx] = COLORS.bottleneck1;
            } else if (displayMode === 'viable_only') {
              outPixels32[idx] = 0;
            } else {
              outPixels32[idx] = COLORS.blocked;
            }
          }
        } else if (outPixels32) {
          if (spotValid) {
            outPixels32[idx] = COLORS.blockedDim;
          } else if (displayMode === 'bottlenecks') {
            outPixels32[idx] = COLORS.blockedMulti;
          } else if (displayMode === 'viable_only') {
            outPixels32[idx] = 0;
          } else {
            outPixels32[idx] = COLORS.blocked;
          }
        }
      }
    }
  }
  return { totalDomainKm2, viableKm2, blockedKm2, soleKm2 };
}

function decodeRegionPng(region, cb) {
  if (decodedRegions.has(region.id)) {
    cb(decodedRegions.get(region.id));
    return;
  }
  if (typeof Image === 'undefined' || typeof document === 'undefined') return;
  const img = new Image();
  img.onload = () => {
    const W = region.width;
    const H = region.height;
    const srcCanvas = document.createElement('canvas');
    srcCanvas.width = W;
    srcCanvas.height = H;
    const sCtx = srcCanvas.getContext('2d', { willReadFrequently: true, colorSpace: 'srgb' }) || srcCanvas.getContext('2d');
    if (!sCtx) return;
    sCtx.drawImage(img, 0, 0);
    const srcData = sCtx.getImageData(0, 0, W, H).data;
    const nPx = W * H;
    const masks = new Uint32Array(nPx);
    const domain = new Uint8Array(nPx);
    const totalRuleKm2 = new Float64Array(24);
    for (let y = 0; y < H; y++) {
      const rowA = region.rowAreaKm2[y];
      let idx = y * W;
      const end = idx + W;
      for (; idx < end; idx++) {
        const off = idx * 4;
        if (srcData[off + 3] >= 128) {
          domain[idx] = 1;
          const m = (srcData[off] | (srcData[off + 1] << 8) | (srcData[off + 2] << 16)) >>> 0;
          masks[idx] = m;
          let tmp = m;
          while (tmp !== 0) {
            const lsb = tmp & -tmp;
            const b = 31 - Math.clz32(lsb);
            if (b < 24) totalRuleKm2[b] += rowA;
            tmp ^= lsb;
          }
        }
      }
    }
    const outCanvas = document.createElement('canvas');
    outCanvas.width = W;
    outCanvas.height = H;
    const outCtx = outCanvas.getContext('2d');
    const imgData = outCtx.createImageData(W, H);
    const out32 = new Uint32Array(imgData.data.buffer);
    const rec = { width: W, height: H, masks, domain, totalRuleKm2, outCanvas, outCtx, imgData, out32 };
    decodedRegions.set(region.id, rec);
    cb(rec);
  };
  img.src = region.image;
}

function formatKm2(v) {
  if (v >= 100) return v.toLocaleString(undefined, { maximumFractionDigits: 1 });
  if (v >= 1) return v.toFixed(1);
  return v.toFixed(2);
}

function pointInRing(lon, lat, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const xi = ring[i][0], yi = ring[i][1];
    const xj = ring[j][0], yj = ring[j][1];
    const intersect = ((yi > lat) !== (yj > lat)) && (lon < (xj - xi) * (lat - yi) / ((yj - yi) || 1e-12) + xi);
    if (intersect) inside = !inside;
  }
  return inside;
}

function pointInPolygonCoords(lon, lat, polyCoords) {
  if (!polyCoords || !polyCoords.length || !pointInRing(lon, lat, polyCoords[0])) return false;
  for (let h = 1; h < polyCoords.length; h++) {
    if (pointInRing(lon, lat, polyCoords[h])) return false;
  }
  return true;
}

function findMunicipality(region, lat, lon) {
  for (const feat of region.geojson.municipalities.features) {
    const bb = feat.properties.bb;
    if (bb && (lon < bb[0] || lon > bb[2] || lat < bb[1] || lat > bb[3])) continue;
    const g = feat.geometry;
    if (!g) continue;
    if (g.type === 'Polygon') {
      if (pointInPolygonCoords(lon, lat, g.coordinates)) return feat.properties;
    } else if (g.type === 'MultiPolygon') {
      for (const poly of g.coordinates) {
        if (pointInPolygonCoords(lon, lat, poly)) return feat.properties;
      }
    }
  }
  return null;
}

function latLngToPixel(region, lat, lng) {
  const R = 6378137.0;
  const mx = R * (lng * Math.PI / 180.0);
  const s = Math.max(-0.9999, Math.min(0.9999, Math.sin(lat * Math.PI / 180.0)));
  const my = 0.5 * R * Math.log((1 + s) / (1 - s));
  const [xmin, ymin, xmax, ymax] = region.bounds3857;
  if (mx < xmin || mx >= xmax || my < ymin || my >= ymax) return null;
  const col = Math.floor((mx - xmin) / (xmax - xmin) * region.width);
  const row = Math.floor((ymax - my) / (ymax - ymin) * region.height);
  if (col < 0 || col >= region.width || row < 0 || row >= region.height) return null;
  return { col, row, idx: row * region.width + col };
}

function inspectLatLng(latlng) {
  state.lastInspectLatLng = latlng;
  const box = document.getElementById('inspect-output');
  const region = currentRegion();
  const rec = decodedRegions.get(region.id);
  const pt = latLngToPixel(region, latlng.lat, latlng.lng);
  if (!pt || !rec || !rec.domain[pt.idx]) {
    if (box) box.innerHTML = '<div class="muted">Outside Ontario land domain for ' + esc(region.shortName) + ' (other province, Great Lakes water, or outside bounds).</div>';
    return { inDomain: false };
  }
  if (typeof L !== 'undefined') {
    if (inspectPin) map.removeLayer(inspectPin);
    inspectPin = L.circleMarker(latlng, { pane: 'inspect-pin', radius: 6, color: '#0f172a', weight: 2, fillColor: '#fbbf24', fillOpacity: 1 }).addTo(map);
  }
  const mask = rec.masks[pt.idx];
  const activeMask = getActiveMask();
  const activeRules = [];
  const inactiveRules = [];
  for (const layer of region.layers) {
    const bitPresent = ((mask & (1 << layer.bit)) >>> 0) !== 0;
    if (!bitPresent) continue;
    if ((activeMask & (1 << layer.bit)) !== 0) activeRules.push(layer);
    else inactiveRules.push(layer);
  }
  const muni = findMunicipality(region, latlng.lat, latlng.lng);
  const muniTitle = muni ? `${muni.n} (${muni.u})` : 'Unorganized Territory / Crown Land';
  const wcoBadge = muni ? (muni.w ? 'WCO Unwilling (Wind)' : 'Willing on WCO List') : 'Unorganized / Crown Territory';
  if (box) {
    const statusHtml = activeRules.length === 0
      ? '<span class="pill pill-green">VIABLE under current checked rules</span>'
      : `<span class="pill pill-red">BLOCKED by ${activeRules.length} active rule${activeRules.length > 1 ? 's' : ''}</span>`;
    const activeHtml = activeRules.length
      ? activeRules.map(l => `<span class="pill pill-red">${esc(l.label)}</span>`).join('')
      : '<span class="muted" style="font-size:11px">None</span>';
    const inactiveHtml = inactiveRules.length
      ? inactiveRules.map(l => `<span class="pill pill-muted">${esc(l.label)}</span>`).join('')
      : '<span class="muted" style="font-size:11px">None</span>';
    box.innerHTML =
      `<div style="font-size:12px;margin-bottom:4px"><strong>${esc(muniTitle)}</strong> · <span style="color:#475569">${esc(wcoBadge)}</span></div>` +
      `<div style="margin-bottom:5px">${statusHtml}</div>` +
      `<div style="font-size:11px;font-weight:700;color:#991b1b;margin-top:4px">Active Exclusions Blocking This Pixel:</div><div>${activeHtml}</div>` +
      `<div style="font-size:11px;font-weight:700;color:#475569;margin-top:5px">Unchecked Present Features (Not Blocking):</div><div>${inactiveHtml}</div>`;
  }
  return { inDomain: true, pixelMask: mask, activeRules: activeRules.map(r => r.key), inactiveRules: inactiveRules.map(r => r.key), municipality: muniTitle };
}

function updateUIAndCanvas() {
  const region = currentRegion();
  const byBit = layerMap(region);
  const rec = decodedRegions.get(region.id);
  const activeMask = getActiveMask();
  if (state.spotlightBit >= 0 && !state.activeBits.has(state.spotlightBit)) {
    state.spotlightBit = -1;
  }

  let res = null;
  if (rec) {
    res = computeWithMasks(
      rec.masks, rec.domain, region.rowAreaKm2, rec.width, rec.height,
      activeMask, state.spotlightBit, state.displayMode, rec.out32
    );
    rec.outCtx.putImageData(rec.imgData, 0, 0);
    if (bitmaskOverlay) bitmaskOverlay.setCanvas(rec.outCanvas, region.boundsWGS84);
  }
  lastResult = res;

  const domainKm2 = res ? res.totalDomainKm2 : region.domainAreaKm2;
  const viableKm2 = res ? res.viableKm2 : 0;
  const blockedKm2 = res ? res.blockedKm2 : domainKm2;
  const vPct = domainKm2 > 0 ? (100 * viableKm2 / domainKm2) : 0;
  const bPct = domainKm2 > 0 ? (100 * blockedKm2 / domainKm2) : 0;
  const mwDensity = state.tech === 'solar' ? 35 : 4;
  const estMw = viableKm2 * mwDensity;

  document.getElementById('stat-viable-km2').textContent = `${formatKm2(viableKm2)} km²`;
  document.getElementById('stat-viable-pct').textContent = `${vPct.toFixed(2)}% of land`;
  document.getElementById('stat-blocked-km2').textContent = `${formatKm2(blockedKm2)} km²`;
  document.getElementById('stat-blocked-pct').textContent = `${bPct.toFixed(2)}% blocked`;
  document.getElementById('bar-viable').style.width = `${Math.min(100, Math.max(0, vPct)).toFixed(2)}%`;
  document.getElementById('stat-mw').textContent = `~${estMw.toLocaleString(undefined, { maximumFractionDigits: 0 })} MW illustrative`;
  document.getElementById('mw-basis').textContent = state.tech === 'solar' ? 'Solar (~35 MW/km²)' : 'Wind (~4 MW/km²)';
  document.getElementById('region-subtitle').textContent = `${region.subtitle} · Pixel grid ~${region.groundResM} m (${region.width}×${region.height})`;

  document.querySelectorAll('[data-tech]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.tech === state.tech);
  });
  document.querySelectorAll('[data-mode]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.mode === state.modeId);
  });
  document.querySelectorAll('[data-region]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.region === state.regionId);
  });

  const modeDescEl = document.getElementById('mode-desc');
  if (modeDescEl) {
    modeDescEl.textContent = state.modeId === 'custom'
      ? 'Make My Own: custom combination of checked exclusions (saved automatically for this region).'
      : (region.modes[state.modeId]?.desc || '');
  }
  const customToolsEl = document.getElementById('custom-tools');
  if (customToolsEl) {
    customToolsEl.style.display = state.modeId === 'custom' ? 'flex' : 'none';
  }

  for (const layer of region.layers) {
    const b = layer.bit;
    if (!layer.isSlope) {
      const cb = document.getElementById('cb-' + b);
      if (cb) cb.checked = state.activeBits.has(b);
    }
    const badge = document.getElementById('badge-' + b);
    if (badge) {
      if (res && state.activeBits.has(b)) {
        const u = res.soleKm2[b];
        badge.textContent = `+${formatKm2(u)} km²`;
        badge.className = 'unlock-badge' + (u < 0.05 ? ' zero' : '');
      } else {
        const tot = Number(region.layerAreasKm2[String(b)] || 0);
        badge.textContent = `${((100 * tot) / domainKm2).toFixed(1)}% footprint`;
        badge.className = 'unlock-badge zero';
      }
    }
  }

  if (region.hasSlopeSwitch) {
    const slopeMode = getSlopeMode();
    document.querySelectorAll('[data-slope]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.slope === slopeMode);
    });
  }

  const bList = document.getElementById('bottleneck-list');
  if (bList) {
    const activeEntries = Array.from(state.activeBits)
      .map(b => ({ layer: byBit.get(b), soleKm2: res ? res.soleKm2[b] : 0 }))
      .filter(x => x.layer)
      .sort((a, b) => b.soleKm2 - a.soleKm2);
    const maxSole = Math.max(0.01, activeEntries[0]?.soleKm2 || 0.01);
    const topEntries = activeEntries.filter(x => x.soleKm2 > 0.01).slice(0, 7);
    if (!topEntries.length) {
      bList.innerHTML = '<div class="muted" style="font-size:11.5px">' + (state.activeBits.size === 0 ? 'All exclusions cleared — 100% of Ontario land shown viable.' : 'No single active rule acts as a sole blocker on >0.01 km².') + '</div>';
    } else {
      bList.innerHTML = topEntries.map(({ layer, soleKm2 }) => {
        const pctBar = Math.min(100, (100 * soleKm2 / maxSole)).toFixed(1);
        const spotActive = state.spotlightBit === layer.bit;
        return `<div class="bneck-row">
          <div class="bneck-top">
            <span class="bneck-name" title="${esc(layer.label)}">${esc(layer.label)}</span>
            <span class="bneck-km2">+${formatKm2(soleKm2)} km²</span>
          </div>
          <div class="bneck-bar-bg"><div class="bneck-bar-fill" style="width:${pctBar}%"></div></div>
          <div class="bneck-actions">
            <button type="button" class="mini-btn ${spotActive ? 'spot-on' : ''}" data-spot="${layer.bit}">${spotActive ? 'Spotlight ON' : 'Spotlight'}</button>
            <button type="button" class="mini-btn drop-btn" data-drop="${layer.bit}">Drop</button>
          </div>
        </div>`;
      }).join('');
    }
  }

  if (state.lastInspectLatLng) inspectLatLng(state.lastInspectLatLng);
}

function buildRegionControls(region) {
  const byBit = layerMap(region);
  document.getElementById('groups-container').innerHTML = region.groups.map(([gKey, gTitle], gIdx) => {
    const gLayers = region.layers.filter(l => l.group === gKey && !l.isSlope);
    const rowsHtml = gLayers.map(l => `
      <div class="layer-row">
        <div class="layer-main">
          <div class="layer-left">
            <input type="checkbox" id="cb-${l.bit}" data-bit="${l.bit}">
            <label class="layer-title" for="cb-${l.bit}">${esc(l.label)}</label>
          </div>
          <div class="layer-sub">${esc(l.note)}</div>
          <div class="src-links">${renderLinks(l.links)}</div>
        </div>
        <div class="layer-right">
          <span class="unlock-badge zero" id="badge-${l.bit}">—</span>
          <button type="button" class="mini-btn" data-spot-row="${l.bit}" title="Highlight pixels blocked ONLY by this layer">Spot</button>
        </div>
      </div>`).join('');
    const sb = region.slopeBits;
    const slopeLinks = (gKey === 'infra' && region.hasSlopeSwitch && sb) ? renderLinks(byBit.get(sb.gt15)?.links || []) : '';
    const slopeHtml = (gKey === 'infra' && region.hasSlopeSwitch && sb) ? `
      <div class="slope-box">
        <div class="layer-title">Terrain Slope Exclusion (MRDEM 30 m)</div>
        <div class="layer-sub" style="margin-left:0">Mutually exclusive (&gt;15°: <span id="badge-${sb.gt15}">—</span> · &gt;10°: <span id="badge-${sb.gt10}">—</span>)</div>
        <div class="src-links" style="margin-left:0;margin-bottom:4px">${slopeLinks}</div>
        <div class="slope-opts">
          <button type="button" class="preset-btn" data-slope="off">Off</button>
          <button type="button" class="preset-btn" data-slope="gt15">&gt; 15°</button>
          <button type="button" class="preset-btn" data-slope="gt10">&gt; 10°</button>
        </div>
      </div>` : '';
    const nCtrl = gLayers.length + (gKey === 'infra' && region.hasSlopeSwitch ? 1 : 0);
    return `<details class="group-details" ${gIdx < 3 ? 'open' : ''}>
      <summary><span>${esc(gTitle)}</span><span style="font-size:11px;color:#64748b">${nCtrl} controls</span></summary>
      <div class="group-body">${rowsHtml}${slopeHtml}</div>
    </details>`;
  }).join('');

  // Deduplicated online data source directory for current region
  const srcMap = new Map();
  for (const l of region.layers) {
    for (const lnk of (l.links || [])) {
      const href = safeUrl(lnk.url);
      if (!href) continue;
      if (!srcMap.has(href)) srcMap.set(href, { label: lnk.label, url: href, layers: [] });
      const entry = srcMap.get(href);
      if (!entry.layers.includes(l.label)) entry.layers.push(l.label);
    }
  }
  const uniqueSources = Array.from(srcMap.values());
  const srcCountEl = document.getElementById('sources-count');
  if (srcCountEl) srcCountEl.textContent = `${uniqueSources.length} online datasets`;
  const srcDirEl = document.getElementById('sources-directory');
  if (srcDirEl) {
    srcDirEl.innerHTML = uniqueSources.map(s => `
      <div class="src-dir-item">
        <a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.label)} ↗</a>
        <div class="src-dir-used">Used by: ${esc(s.layers.join(', '))}</div>
      </div>`).join('');
  }

  document.getElementById('corridor-select').innerHTML = region.corridors.map(c =>
    `<option value="${esc(c.id)}">${esc(c.label)}</option>`
  ).join('');
}

function bindStaticListeners() {
  const regHost = document.getElementById('region-switch');
  regHost.innerHTML = Object.values(D.regions).map(r =>
    `<button type="button" class="seg-btn" data-region="${esc(r.id)}">${esc(r.shortName)}</button>`
  ).join('');
  regHost.onclick = e => {
    const btn = e.target.closest('[data-region]');
    if (btn) setRegion(btn.dataset.region);
  };

  document.getElementById('tech-switch').onclick = e => {
    const btn = e.target.closest('[data-tech]');
    if (btn) setTech(btn.dataset.tech);
  };

  document.getElementById('modes-grid').onclick = e => {
    const btn = e.target.closest('[data-mode]');
    if (btn) setMode(btn.dataset.mode);
  };

  document.getElementById('custom-tools').onclick = e => {
    const cp = e.target.closest('[data-copy-mode]');
    if (cp) { copyModeToCustom(cp.dataset.copyMode); return; }
    if (e.target.closest('#btn-clear-all')) clearAllCustom();
  };

  document.getElementById('bottleneck-list').onclick = e => {
    const spotBtn = e.target.closest('[data-spot]');
    if (spotBtn) {
      const b = Number(spotBtn.dataset.spot);
      setSpotlight(state.spotlightBit === b ? -1 : b);
      return;
    }
    const dropBtn = e.target.closest('[data-drop]');
    if (dropBtn) {
      setBit(Number(dropBtn.dataset.drop), false);
    }
  };

  const grpHost = document.getElementById('groups-container');
  grpHost.onchange = e => {
    const cb = e.target.closest('input[data-bit]');
    if (cb) setBit(Number(cb.dataset.bit), cb.checked);
  };
  grpHost.onclick = e => {
    const sl = e.target.closest('[data-slope]');
    if (sl) { setSlopeMode(sl.dataset.slope); return; }
    const sp = e.target.closest('[data-spot-row]');
    if (sp) {
      const b = Number(sp.dataset.spotRow);
      if (!state.activeBits.has(b)) setBit(b, true);
      setSpotlight(state.spotlightBit === b ? -1 : b);
    }
  };

  document.getElementById('display-mode').onchange = e => {
    setDisplayMode(e.target.value);
  };
  document.getElementById('opacity-slider').oninput = e => {
    state.opacity = Number(e.target.value) / 100.0;
    document.getElementById('opacity-val').textContent = e.target.value + '%';
    if (bitmaskOverlay) bitmaskOverlay.setOpacity(state.opacity);
  };
  document.getElementById('corridor-select').onchange = e => {
    const corr = currentRegion().corridors.find(c => c.id === e.target.value);
    if (corr && typeof L !== 'undefined') map.fitBounds(L.latLngBounds(corr.bounds), { padding: [16, 16] });
  };

  const syncOv = (id, key) => {
    document.getElementById(id).onchange = e => {
      state.overlays[key] = e.target.checked;
      syncVectorOverlays();
    };
  };
  syncOv('ov-munis', 'munis');
  syncOv('ov-power', 'power');
  syncOv('ov-box', 'box');

  document.getElementById('btn-copy-decision').onclick = () => {
    const txt = exportDecisionText();
    const ta = document.getElementById('decision-textarea');
    ta.value = txt;
    ta.style.display = 'block';
    if (navigator?.clipboard?.writeText) {
      navigator.clipboard.writeText(txt).catch(() => {});
    }
    document.getElementById('copy-status').textContent = 'Decision summary ready below (copied if clipboard permitted).';
  };
}

function rebuildRegionVectors(region) {
  if (typeof L === 'undefined') return;
  [muniLayer, powerLayer, boxLayer].forEach(l => { if (l && map.hasLayer(l)) map.removeLayer(l); });

  muniLayer = L.geoJSON(region.geojson.municipalities, {
    pane: 'vec-munis',
    style: f => ({
      color: f.properties.w ? '#991b1b' : '#334155',
      weight: region.id === 'ontario_all' ? 0.8 : 1.0,
      opacity: f.properties.w ? 0.65 : 0.42,
      dashArray: f.properties.w ? '4 3' : null,
      fill: false,
    }),
    interactive: false,
  });

  boxLayer = L.geoJSON(region.geojson.studyBox, {
    pane: 'vec-box',
    style: { color: '#0f172a', weight: 1.8, opacity: 0.85, fill: false },
    interactive: false,
  });

  const pLines = L.geoJSON(region.geojson.powerLines, {
    pane: 'vec-power',
    style: { color: '#7c3aed', weight: region.id === 'ontario_all' ? 1.3 : 1.8, opacity: 0.85 },
    onEachFeature: (f, l) => l.bindTooltip('Transmission: ' + esc(f.properties.v), { sticky: true }),
  });
  const pSubs = L.geoJSON(region.geojson.substations, {
    pane: 'vec-power',
    pointToLayer: (f, ll) => L.circleMarker(ll, { radius: region.id === 'ontario_all' ? 3 : 4, color: '#4c1d95', weight: 1, fillColor: '#a855f7', fillOpacity: 0.9 }),
    onEachFeature: (f, l) => l.bindTooltip(esc(f.properties.n), { sticky: true }),
  });
  powerLayer = L.layerGroup([pLines, pSubs]);
  syncVectorOverlays();
}

function syncVectorOverlays() {
  if (typeof L === 'undefined') return;
  if (muniLayer) { state.overlays.munis ? muniLayer.addTo(map) : map.removeLayer(muniLayer); }
  if (boxLayer) { state.overlays.box ? boxLayer.addTo(map) : map.removeLayer(boxLayer); }
  if (powerLayer) { state.overlays.power ? powerLayer.addTo(map) : map.removeLayer(powerLayer); }
}

function setRegion(regionId) {
  if (!D.regions[regionId]) return;
  state.regionId = regionId;
  state.lastInspectLatLng = null;
  if (inspectPin && typeof L !== 'undefined') { map.removeLayer(inspectPin); inspectPin = null; }
  const region = D.regions[regionId];
  syncActiveBitsFromState();

  buildRegionControls(region);
  rebuildRegionVectors(region);
  if (typeof L !== 'undefined') map.fitBounds(L.latLngBounds(region.boundsWGS84), { padding: [16, 16] });
  document.getElementById('inspect-output').innerHTML = '<div class="muted">Click any Ontario pixel inside ' + esc(region.shortName) + ' to inspect its municipality and active blocking vs. unchecked layers.</div>';
  decodeRegionPng(region, rec => {
    if (!bitmaskOverlay && CanvasBitmaskOverlay) {
      bitmaskOverlay = new CanvasBitmaskOverlay(rec.outCanvas, region.boundsWGS84, { pane: 'raster-mask', opacity: state.opacity, interactive: false }).addTo(map);
    }
    updateUIAndCanvas();
  });
  updateUIAndCanvas();
}

function setMode(modeId) {
  if (modeId !== 'custom' && !currentRegion().modes[modeId]) return;
  state.modeId = modeId;
  syncActiveBitsFromState();
  updateUIAndCanvas();
}

function setTech(tech) {
  state.tech = (tech === 'solar' ? 'solar' : 'wind');
  if (state.modeId !== 'custom') {
    syncActiveBitsFromState();
  }
  updateUIAndCanvas();
}

function copyModeToCustom(srcMode) {
  const m = currentRegion().modes[srcMode];
  if (!m) return;
  state.modeId = 'custom';
  state.activeBits = new Set(m[state.tech] || m.wind || []);
  state.spotlightBit = -1;
  saveCurrentAsCustom();
  updateUIAndCanvas();
}

function clearAllCustom() {
  state.modeId = 'custom';
  state.activeBits = new Set();
  state.spotlightBit = -1;
  saveCurrentAsCustom();
  updateUIAndCanvas();
}

function setBit(bit, on) {
  state.modeId = 'custom';
  if (on) state.activeBits.add(bit);
  else state.activeBits.delete(bit);
  saveCurrentAsCustom();
  updateUIAndCanvas();
}

function setSlopeMode(mode) {
  const reg = currentRegion();
  if (!reg.hasSlopeSwitch || !reg.slopeBits) return;
  state.modeId = 'custom';
  state.activeBits.delete(reg.slopeBits.gt10);
  state.activeBits.delete(reg.slopeBits.gt15);
  if (mode === 'gt15') state.activeBits.add(reg.slopeBits.gt15);
  else if (mode === 'gt10') state.activeBits.add(reg.slopeBits.gt10);
  saveCurrentAsCustom();
  updateUIAndCanvas();
}

function setDisplayMode(mode) {
  state.displayMode = mode;
  updateUIAndCanvas();
}

function setSpotlight(bit) {
  state.spotlightBit = bit;
  updateUIAndCanvas();
}

function modeDisplayName(modeId, region) {
  if (modeId === 'custom') return 'Make My Own (Custom)';
  return region.modes[modeId]?.label || modeId;
}

function exportDecisionText() {
  const region = currentRegion();
  const domKm2 = lastResult ? lastResult.totalDomainKm2 : region.domainAreaKm2;
  const viableKm2 = lastResult ? lastResult.viableKm2 : 0;
  const pct = domKm2 > 0 ? (100 * viableKm2 / domKm2).toFixed(2) : '0.00';
  const fmtLine = (chk, l) => {
    const mdLinks = (l.links || []).map(x => `[${x.label}](${x.url})`).join(', ');
    return `- [${chk}] ${l.label} (${l.key})` + (mdLinks ? ` — ${mdLinks}` : '');
  };
  const kept = region.layers.filter(l => state.activeBits.has(l.bit)).map(l => fmtLine('x', l));
  const dropped = region.layers.filter(l => !state.activeBits.has(l.bit)).map(l => fmtLine(' ', l));
  const techLabel = state.tech === 'solar' ? 'Solar (~35 MW/km²)' : 'Wind (~4 MW/km²)';
  return [
    `## REZ Rule Selection — ${region.name}`,
    `Technology: ${techLabel}`,
    `Access Mode: ${modeDisplayName(state.modeId, region)}`,
    `Viable Land: ${formatKm2(viableKm2)} km² (${pct}% of ${formatKm2(domKm2)} km²)`,
    ``,
    `### Kept Hard Exclusions (${kept.length})`,
    ...kept,
    ``,
    `### Dropped / Non-Excluding Layers (${dropped.length})`,
    ...dropped,
  ].join('\n');
}

if (typeof L !== 'undefined') {
  map.on('click', e => inspectLatLng(e.latlng));
}

bindStaticListeners();
setRegion(D.defaultRegionId);

window.__EXPLORER_API__ = {
  getState: () => ({
    regionId: state.regionId,
    modeId: state.modeId,
    tech: state.tech,
    activeBits: Array.from(state.activeBits).sort((a, b) => a - b),
    customBits: Array.from(getOrInitCustomBits(state.regionId)).sort((a, b) => a - b),
    activeMask: getActiveMask(),
    displayMode: state.displayMode,
    spotlightBit: state.spotlightBit,
    slopeMode: getSlopeMode(),
    hasSlopeSwitch: currentRegion().hasSlopeSwitch,
    slopeBits: currentRegion().slopeBits,
    modes: ['open', 'reference', 'limited', 'custom'],
    lastResult: lastResult ? {
      totalDomainKm2: lastResult.totalDomainKm2,
      viableKm2: lastResult.viableKm2,
      blockedKm2: lastResult.blockedKm2,
      soleKm2: Array.from(lastResult.soleKm2),
    } : null,
  }),
  getRegionCatalog: () => currentRegion().layers,
  setRegion,
  setMode,
  setTech,
  copyModeToCustom,
  clearAllCustom,
  setBit,
  setSlopeMode,
  setDisplayMode,
  setSpotlight,
  inspectLatLng,
  exportDecisionText,
  computeWithMasks,
  registerDecodedRegion(regionId, rec) {
    decodedRegions.set(regionId, rec);
    if (state.regionId === regionId) updateUIAndCanvas();
  },
};
})();
"""


def main() -> None:
    before_map = check_map_unchanged()

    wco = read_json(WCO_PATH)
    wco_listed_ids = {
        str(e["official_boundary_match"]["id"]): e
        for e in wco["entries"]
        if e.get("official_boundary_match") and e["official_boundary_match"]["tier"] != "Upper Tier Municipality"
    }

    regions_payload = {}
    diagnostics = {}

    ont_payload, ont_diag = build_ontario_all_payload(wco_listed_ids)
    regions_payload["ontario_all"] = ont_payload
    diagnostics["ontario_all"] = ont_diag
    print(
        f"[Explorer · ontario_all] {ont_diag['width']}x{ont_diag['height']} (~{ont_diag['ground_res_m']} m) | "
        f"PNG={ont_diag['png_mb']} MB | area={ont_diag['domain_area_3857_km2']:,.1f} km2 "
        f"(vs 250m Albers {ont_diag['area_diff_pct']:+.3f}%) | munis={ont_diag['municipalities_count']} "
        f"(WCO unwilling={ont_diag['unwilling_munis_count']})"
    )

    for region in REGIONAL_CONFIGS:
        r_payload, r_diag = build_regional_payload(region, wco_listed_ids)
        regions_payload[region["id"]] = r_payload
        diagnostics[region["id"]] = r_diag
        print(
            f"[Explorer · {region['id']}] {r_diag['width']}x{r_diag['height']} (~{r_diag['ground_res_m']} m) | "
            f"PNG={r_diag['png_mb']} MB | area={r_diag['domain_area_3857_km2']:,.1f} km2 "
            f"(vs 50m UTM {r_diag['area_diff_pct']:+.3f}%) | munis={r_diag['municipalities_count']} "
            f"(WCO unwilling={r_diag['unwilling_munis_count']})"
        )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    def_b = regions_payload["ontario_all"]["boundsWGS84"]
    centre_lat = 0.5 * (def_b[0][0] + def_b[1][0])
    centre_lon = 0.5 * (def_b[0][1] + def_b[1][1])

    m = folium.Map(location=[centre_lat, centre_lon], zoom_start=5, tiles=None, prefer_canvas=True, zoom_control=False)
    m._id = "ex_explorer"
    m.default_js = []
    m.default_css = []
    figure = m.get_root()
    figure._id = "ex_explorer_figure"

    leaflet_css = re.sub(
        r"""url\((["']?)(images/[^)"']+)\1\)""",
        lambda match: "url(" + data_url("assets/vendor/" + match.group(2)) + ")",
        (ROOT / "assets/vendor/leaflet.css").read_text(),
    )
    figure.header.add_child(Element("<style>" + leaflet_css + "</style>"))
    figure.header.add_child(Element("<script>" + (ROOT / "assets/vendor/leaflet.js").read_text().split("//# sourceMappingURL=")[0] + "</script>"))

    for idx, base in enumerate(read_json(ROOT / "data/basemaps.json")):
        url = base["template"]
        if base.get("provider") == "carto":
            url += "?key=" + carto_browser_key()
        tile = folium.TileLayer(
            tiles=url,
            name=base["title"],
            attr=base["credit"],
            max_native_zoom=base.get("maxNativeZoom", 19),
            max_zoom=19,
            show=bool(base.get("default")),
            overlay=False,
        )
        tile._id = f"ex_base_{idx}"
        tile.add_to(m)

    control = folium.LayerControl(position="topright", collapsed=True)
    control._id = "ex_basemaps"
    control.add_to(m)

    figure.header.add_child(Element(
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Ontario REZ — Consolidated Interactive Exclusion Explorer</title>"
        f"<style>{CSS_STYLE}</style>"
    ))

    payload = {
        "generatedUtc": utc_now(),
        "defaultRegionId": "ontario_all",
        "regions": regions_payload,
    }
    json_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")

    google_logo = base64.b64encode((ROOT / "assets/vendor/google-maps-logo.png").read_bytes()).decode("ascii")
    sidebar_html = """<aside>
<div>
  <h1>Ontario REZ Exclusion Explorer</h1>
  <p class="sub" id="region-subtitle">Toggle exclusion layers across all of Ontario (986,005 km²) with direct links to each official dataset.</p>
</div>
<div class="card">
  <div class="section-head"><span>Region &amp; Corridor</span></div>
  <div class="seg-row" id="region-switch"></div>
  <div style="margin-top:7px" class="ctrl-grid">
    <select id="corridor-select" aria-label="Zoom to corridor"></select>
  </div>
</div>
<div class="card">
  <div class="section-head"><span>Live Viability Dashboard</span></div>
  <div class="stats-grid">
    <div class="stat-box viable">
      <div class="stat-lbl">VIABLE LAND</div>
      <div class="stat-val" id="stat-viable-km2">—</div>
      <div class="stat-sub" id="stat-viable-pct">—</div>
    </div>
    <div class="stat-box blocked">
      <div class="stat-lbl">UNVIABLE / EXCLUDED</div>
      <div class="stat-val" id="stat-blocked-km2">—</div>
      <div class="stat-sub" id="stat-blocked-pct">—</div>
    </div>
  </div>
  <div class="bar-track"><div class="bar-viable" id="bar-viable"></div></div>
  <div class="mw-row">
    <span id="stat-mw">—</span>
    <span id="mw-basis" style="font-size:11px;color:#64748b;font-weight:600">Wind (~4 MW/km²)</span>
  </div>
</div>
<div class="card">
  <div class="section-head"><span>Siting Access Mode (reV Framework)</span></div>
  <div class="tech-row" id="tech-switch">
    <button type="button" class="seg-btn active" data-tech="wind">Wind (~4 MW/km²)</button>
    <button type="button" class="seg-btn" data-tech="solar">Solar (~35 MW/km²)</button>
  </div>
  <div class="modes-grid" id="modes-grid">
    <button type="button" class="mode-btn" data-mode="open"><strong>Open Access</strong><span>Least restrictive</span></button>
    <button type="button" class="mode-btn" data-mode="reference"><strong>Reference Access</strong><span>Standard practice</span></button>
    <button type="button" class="mode-btn" data-mode="limited"><strong>Limited Access</strong><span>Most restrictive</span></button>
    <button type="button" class="mode-btn" data-mode="custom"><strong>Make My Own</strong><span>Custom checkboxes</span></button>
  </div>
  <div class="mode-desc" id="mode-desc">—</div>
  <div class="custom-tools" id="custom-tools" style="display:none">
    <button type="button" class="mini-btn" data-copy-mode="open">Start from Open</button>
    <button type="button" class="mini-btn" data-copy-mode="reference">Start from Reference</button>
    <button type="button" class="mini-btn" data-copy-mode="limited">Start from Limited</button>
    <button type="button" class="mini-btn drop-btn" id="btn-clear-all">Clear All</button>
  </div>
</div>
<div class="card">
  <div class="section-head"><span>What Is Constricting Us Most?</span><span style="font-weight:500;text-transform:none">1-rule unlock</span></div>
  <div class="bneck-list" id="bottleneck-list"></div>
</div>
<div id="groups-container" style="display:flex;flex-direction:column;gap:8px"></div>
<details class="group-details" id="sources-card">
  <summary><span>All Online Data Sources</span><span id="sources-count" style="font-size:11px;color:#64748b">—</span></summary>
  <div class="group-body" id="sources-directory"></div>
</details>
<div class="card">
  <div class="section-head"><span>Display &amp; Map Overlays</span></div>
  <div class="ctrl-grid">
    <select id="display-mode" aria-label="Display mode">
      <option value="viable_blocked">Viable (Green) + Unviable (Red)</option>
      <option value="bottlenecks">Highlight 1-Rule Bottlenecks (Amber vs Multi-Blocked)</option>
      <option value="viable_only">Viable Land Only (Hide Unviable)</option>
    </select>
    <div>
      <label for="opacity-slider"><strong>Overlay opacity:</strong> <span id="opacity-val">74%</span></label>
      <input id="opacity-slider" type="range" min="20" max="95" value="74" style="width:100%">
    </div>
    <label class="chk-inline"><input type="checkbox" id="ov-munis" checked> Municipality outlines (dashed red = WCO unwilling)</label>
    <label class="chk-inline"><input type="checkbox" id="ov-power"> Transmission lines &amp; substations</label>
    <label class="chk-inline"><input type="checkbox" id="ov-box" checked> Province / study boundary outline</label>
  </div>
</div>
<div class="card">
  <div class="section-head"><span>Click Map Pixel Inspector</span></div>
  <div id="inspect-output" style="font-size:11.5px;color:#475569">Click anywhere on the map to see municipality, WCO status, active blocking exclusions, and unchecked features present there.</div>
  <div class="export-row">
    <button type="button" class="primary-btn" id="btn-copy-decision">Copy / Export Selected Rule Set</button>
  </div>
  <div id="copy-status" style="font-size:11px;color:#0f766e;margin-top:4px"></div>
  <textarea class="export-box" id="decision-textarea" readonly></textarea>
</div>
</aside>"""

    legend_html = """<div class="map-legend">
  <span><i class="swatch" style="background:#16a34a"></i>Viable</span>
  <span><i class="swatch" style="background:#dc2626"></i>Unviable</span>
  <span><i class="swatch" style="background:#facc15"></i>1-Rule Bottleneck / Spotlight</span>
  <span><i class="swatch" style="background:#7f1d1d"></i>Multi-Blocked</span>
</div>"""

    raw_html = figure.render()
    raw_html = raw_html.replace("<body>", "<body>\n<div class='wrap'>\n" + sidebar_html + "\n<main>", 1)
    google_div = legend_html + '\n<div id="google-brand"><img alt="Google Maps" src="data:image/png;base64,' + google_logo + '"></div>\n</main>\n</div>'
    raw_html = raw_html.replace("</body>", google_div + "\n</body>", 1)
    final_html = raw_html.replace("</html>", "<script>" + EXPLORER_SCRIPT.replace("__PAYLOAD__", json_str) + "</script>\n</html>", 1)

    html_path = OUT_DIR / "Exclusion Sensitivity Explorer.html"
    html_path.write_text(final_html, encoding="utf-8")

    after_map = check_map_unchanged()
    if before_map != after_map:
        raise RuntimeError("Protected main map files changed unexpectedly")

    html_mb = round(html_path.stat().st_size / 1e6, 2)
    write_json(OUT_DIR / "manifest.json", {
        "generated_utc": utc_now(),
        "html_path": relative(html_path),
        "html_mb": html_mb,
        "default_region": "ontario_all",
        "regions": diagnostics,
        "map_protection": after_map,
    })
    print(f"[Explorer Built] {relative(html_path)} ({html_mb} MB) | manifest written", flush=True)


if __name__ == "__main__":
    main()
