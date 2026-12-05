"""Acquire and prepare Southwestern Ontario datasets for hybrid OSM + official REZ screening.

Preserves all historical Nov 25-28 raw files, runs, and baseline manifests untouched.
Writes new raw acquisitions under data/screening/raw/2026-11-29/ and prepared
Southwestern Ontario vectors under data/screening/prepared/sw_ontario/.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from zipfile import ZipFile

import certifi
import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds
from rasterio.windows import Window
import requests
import shapely
from shapely import wkb
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tools.screening.acquire_reviewed_infrastructure import ROADS as ORN_GDB, cut_measured, native_measured_parts  # noqa: E402
from common import check_map_unchanged, owned, read_json, relative, sha256, utc_now, write_json  # noqa: E402
from download_rasters import DEM_STAC, slope_degrees  # noqa: E402
from run_osm_reviewed_pilot import (  # noqa: E402
    OSM_ACTIVE_RAIL,
    OSM_EXCLUDED_AMENITY,
    OSM_EXCLUDED_LANDUSE,
    OSM_EXCLUDED_LEISURE,
    OSM_EXCLUDED_MAN_MADE,
    OSM_EXCLUDED_TOURISM,
    OSM_LOCAL_ROADS,
    OSM_MAJOR_HIGHWAYS,
    clean_geoms,
    parse_hstore,
)

CRS = "EPSG:26917"
SW_GRID_BOUNDS = (320000.0, 4615000.0, 630000.0, 5025000.0)
SW_HALO_26917 = box(
    SW_GRID_BOUNDS[0] - 2000.0,
    SW_GRID_BOUNDS[1] - 2000.0,
    SW_GRID_BOUNDS[2] + 2000.0,
    SW_GRID_BOUNDS[3] + 2000.0,
)
SW_HALO_WGS84 = (-83.20, 41.62, -79.38, 45.42)  # minx, miny, maxx, maxy

SW_UPPER_TIERS = frozenset({
    "COUNTY OF ESSEX",
    "COUNTY OF LAMBTON",
    "COUNTY OF MIDDLESEX",
    "COUNTY OF ELGIN",
    "COUNTY OF OXFORD",
    "COUNTY OF PERTH",
    "COUNTY OF HURON",
    "COUNTY OF BRUCE",
    "COUNTY OF GREY",
    "COUNTY OF WELLINGTON",
    "COUNTY OF DUFFERIN",
    "REGIONAL MUNICIPALITY OF WATERLOO",
})

SW_SINGLE_TIERS = frozenset({
    "CITY OF WINDSOR",
    "TOWNSHIP OF PELEE",
    "MUNICIPALITY OF CHATHAM-KENT",
    "CITY OF LONDON",
    "CITY OF ST. THOMAS",
    "CITY OF STRATFORD",
    "TOWN OF ST. MARYS",
    "CITY OF GUELPH",
    "COUNTY OF BRANT",
    "CITY OF BRANTFORD",
    "NORFOLK COUNTY",
    "HALDIMAND COUNTY",
})

RAW_DIR = ROOT / "data" / "screening" / "raw" / "2026-11-29"
OSM_DIR = RAW_DIR / "osm"
SW_RAW_DIR = RAW_DIR / "sw_ontario"
PREP_DIR = ROOT / "data" / "screening" / "prepared" / "sw_ontario"
MANIFEST_PATH = ROOT / "data" / "screening" / "manifests" / "sw_ontario_2026-11-29.json"

GEOFABRIK_PBF_URL = "https://download.geofabrik.de/north-america/canada/ontario-latest.osm.pbf"
SOIL_CLI_URL = "https://ws.lioservices.lrc.gov.on.ca/arcgis4/rest/services/AIA/AIA_Map/MapServer/29"
NHS_URL = "https://ws.lioservices.lrc.gov.on.ca/arcgis2/rest/services/LIO_OPEN_DATA/LIO_Open06/MapServer/22"

_THREAD_LOCAL = threading.local()


def ensure_ca_bundle() -> tuple[Path, ssl.SSLContext]:
    """Combine certifi CAs + macOS Keychain root certificates into a cached PEM file."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    bundle_path = RAW_DIR / ".ca_bundle.pem"
    parts = [Path(certifi.where()).read_text(encoding="utf-8")]
    for keychain in (
        "/System/Library/Keychains/SystemRootCertificates.keychain",
        "/Library/Keychains/System.keychain",
    ):
        if Path(keychain).exists():
            res = subprocess.run(
                ["/usr/bin/security", "find-certificate", "-a", "-p", keychain],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0 and "BEGIN CERTIFICATE" in res.stdout:
                parts.append(res.stdout)
    combined = "\n".join(parts) + "\n"
    if not bundle_path.exists() or bundle_path.read_text(encoding="utf-8") != combined:
        bundle_path.write_text(combined, encoding="utf-8")
    ctx = ssl.create_default_context(cafile=str(bundle_path))
    return bundle_path, ctx


CA_BUNDLE_PATH, SSL_CTX = ensure_ca_bundle()


def get_session() -> requests.Session:
    if not hasattr(_THREAD_LOCAL, "session"):
        s = requests.Session()
        s.headers["User-Agent"] = "Ontario-REZ-Capstone-Screening/1.0"
        s.verify = str(CA_BUNDLE_PATH)
        _THREAD_LOCAL.session = s
    return _THREAD_LOCAL.session


def request_json(url: str, params: dict, output: Path | None = None, *, post: bool = False, timeout: int = 120) -> dict:
    method = "POST" if post else "GET"
    if output is not None:
        receipt_path = output.with_suffix(output.suffix + ".request.json")
        if output.exists() and receipt_path.exists():
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if (
                receipt.get("url") == url
                and receipt.get("params") == params
                and receipt.get("method") == method
                and receipt.get("sha256") == sha256(output)
            ):
                payload = json.loads(output.read_bytes())
                if "error" not in payload:
                    return payload

    last_err = None
    session = get_session()
    for attempt in range(5):
        try:
            kwargs = {"data" if post else "params": params}
            resp = session.request(method, url, timeout=(20, timeout), **kwargs)
            resp.raise_for_status()
            payload = resp.json()
            if "error" in payload:
                raise ValueError(f"ArcGIS error payload: {payload['error']}")
            if output is not None:
                output.parent.mkdir(parents=True, exist_ok=True)
                tmp = output.with_suffix(output.suffix + ".part")
                tmp.write_bytes(resp.content)
                tmp.replace(output)
                write_json(
                    output.with_suffix(output.suffix + ".request.json"),
                    {
                        "url": url,
                        "method": method,
                        "params": params,
                        "retrieved_utc": utc_now(),
                        "http_status": resp.status_code,
                        "bytes": output.stat().st_size,
                        "sha256": sha256(output),
                    },
                )
            return payload
        except Exception as exc:
            last_err = exc
            if attempt < 4:
                time.sleep(min(20, 1.5 * (2 ** attempt)))
    raise RuntimeError(f"{url}: {last_err}")


def artifact_record(path: Path, **extra) -> dict:
    rec = {
        "path": relative(path),
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
    }
    rec.update(extra)
    return rec


# ---------------------------------------------------------------------------
# 1A. Local Provincial Extractions
# ---------------------------------------------------------------------------

def prepare_sw_boundary() -> dict:
    PREP_DIR.mkdir(parents=True, exist_ok=True)
    out_gpkg = PREP_DIR / "sw_ontario_boundary.gpkg"
    muni_path = owned("data/screening/raw/2026-11-25/vectors/municipal/municipal.geojson")
    df = pyogrio.read_dataframe(muni_path)
    sel = df[
        (df["UPPER_TIER_MUNICIPALITY"].isin(SW_UPPER_TIERS) | df["MUNICIPAL_NAME"].isin(SW_SINGLE_TIERS))
        & df["MUNICIPAL_AREA_EXTENT_TYPE"].isin(["Mainland", "Islands"])
    ].copy()
    sel = clean_geoms(sel.to_crs(CRS))
    cols = [
        c
        for c in (
            "OGF_ID",
            "MUNICIPAL_NAME",
            "MUNICIPAL_TYPE",
            "MUNID",
            "MAH_CODE",
            "MUNICIPAL_AREA_EXTENT_TYPE",
            "UPPER_TIER_MUNICIPALITY",
            "geometry",
        )
        if c in sel.columns
    ]
    sel = sel[cols].reset_index(drop=True)
    land_union_geom = shapely.union_all(sel.geometry.array)
    if not land_union_geom.is_valid:
        land_union_geom = shapely.make_valid(land_union_geom)
    union_gdf = gpd.GeoDataFrame(
        {"region": ["Southwestern Ontario"], "area_km2": [round(float(land_union_geom.area) / 1e6, 4)]},
        geometry=[land_union_geom],
        crs=CRS,
    )

    tmp = out_gpkg.with_suffix(".gpkg.part")
    tmp.unlink(missing_ok=True)
    pyogrio.write_dataframe(sel, tmp, layer="municipalities", driver="GPKG")
    pyogrio.write_dataframe(union_gdf, tmp, layer="land_union", driver="GPKG", append=False)
    tmp.replace(out_gpkg)

    b = [round(float(v), 2) for v in union_gdf.total_bounds]
    rec = artifact_record(
        out_gpkg,
        municipality_count=int(sel["MUNICIPAL_NAME"].nunique()),
        polygon_count=int(len(sel)),
        land_area_km2=round(float(land_union_geom.area) / 1e6, 2),
        bounds_26917=b,
        crs=CRS,
    )
    print(
        f"[1A Boundary] {rec['municipality_count']} municipalities ({rec['polygon_count']} land polygons) | "
        f"Area: {rec['land_area_km2']:,.1f} km² | Bounds: {b}",
        flush=True,
    )
    return rec


def prepare_ggh_ag_sw() -> dict:
    PREP_DIR.mkdir(parents=True, exist_ok=True)
    out_gpkg = PREP_DIR / "ggh_agricultural_land_base_sw.gpkg"
    zip_path = owned("data/screening/raw/2026-11-25/vectors/agricultural_land_base/AgriculturalLandBaseGGH.zip")
    with tempfile.TemporaryDirectory(prefix="rez-ggh-sw-") as tmpdir:
        with ZipFile(zip_path) as zf:
            for member in zf.infolist():
                parts = Path(member.filename).parts
                if member.filename.startswith("/") or ".." in parts or not parts or parts[0] != "Agricultural_Land_Base.gdb":
                    raise ValueError(f"Unexpected archive entry {member.filename!r}")
                zf.extract(member, tmpdir)
        native = pyogrio.read_dataframe(
            Path(tmpdir) / "Agricultural_Land_Base.gdb",
            layer="Agricultural_Land_Base_GGH",
        )
    projected = native.to_crs(CRS)
    selected = clean_geoms(projected[projected.intersects(SW_HALO_26917)])
    tmp = out_gpkg.with_suffix(".gpkg.part")
    tmp.unlink(missing_ok=True)
    pyogrio.write_dataframe(selected, tmp, layer="agricultural_land_base", driver="GPKG")
    tmp.replace(out_gpkg)
    counts = selected["Identification"].value_counts().to_dict() if "Identification" in selected.columns else {}
    rec = artifact_record(
        out_gpkg,
        feature_count=int(len(selected)),
        source_feature_count=int(len(native)),
        identification_counts={str(k): int(v) for k, v in counts.items()},
    )
    print(f"[1A GGH Ag] {rec['feature_count']:,} / {rec['source_feature_count']:,} features in SW halo: {counts}", flush=True)
    return rec


def prepare_orn_major_highways_sw() -> dict:
    PREP_DIR.mkdir(parents=True, exist_ok=True)
    out_gpkg = PREP_DIR / "orn_major_highways_sw.gpkg"
    bounds_4269 = transform_bounds(CRS, "EPSG:4269", *SW_HALO_26917.bounds, densify_pts=31)
    roads = pyogrio.read_dataframe(ORN_GDB, layer="ORN_ROAD_NET_ELEMENT", bbox=bounds_4269)
    roads = roads[roads["ROAD_ELEMENT_TYPE"] == "ROAD ELEMENT"].copy()
    events = pyogrio.read_dataframe(
        ORN_GDB,
        layer="ORN_ROAD_CLASS",
        where="ROAD_CLASS IN ('Freeway', 'Expressway / Highway')",
    )
    matched = roads.merge(events, left_on="OGF_ID", right_on="ORN_ROAD_NET_ELEMENT_ID", suffixes=("_road", "_event"))
    matched["EVENT_START_M"] = matched[["FROM_MEASURE", "TO_MEASURE"]].min(axis=1)
    matched["EVENT_END_M"] = matched[["FROM_MEASURE", "TO_MEASURE"]].max(axis=1)
    partial = matched[(matched["EVENT_START_M"].abs() > 0.001) | ((matched["EVENT_END_M"] - matched["LENGTH"]).abs() > 0.01)]

    measured = {}
    partial_ids = partial["OGF_ID"].unique().tolist()
    for i in range(0, len(partial_ids), 200):
        measured.update(native_measured_parts(ORN_GDB, partial_ids[i : i + 200]))

    geoms = []
    for row in matched.itertuples():
        oid = int(row.OGF_ID)
        if row.EVENT_START_M < 0 or row.EVENT_END_M <= row.EVENT_START_M or row.EVENT_END_M > row.LENGTH + 0.01:
            raise ValueError(f"Invalid ORN event interval on OGF_ID={oid}")
        geoms.append(cut_measured(measured[oid], row.EVENT_START_M, row.EVENT_END_M) if oid in measured else row.geometry)

    matched = gpd.GeoDataFrame(matched.drop(columns=["geometry"]), geometry=geoms, crs=roads.crs).to_crs(CRS)
    matched.geometry = matched.geometry.intersection(SW_HALO_26917)
    matched = matched[matched.geometry.notna() & ~matched.geometry.is_empty].copy()
    matched = matched[["OGF_ID", "ROAD_CLASS", "geometry"]].reset_index(drop=True)

    tmp = out_gpkg.with_suffix(".gpkg.part")
    tmp.unlink(missing_ok=True)
    pyogrio.write_dataframe(matched, tmp, layer="major_highways", driver="GPKG")
    tmp.replace(out_gpkg)
    rec = artifact_record(
        out_gpkg,
        feature_count=int(len(matched)),
        partial_events_cut=int(len(partial)),
        length_km=round(float(matched.geometry.length.sum()) / 1000.0, 2),
    )
    print(
        f"[1A ORN Major Highways] {rec['feature_count']:,} segments ({rec['length_km']:,.1f} km, "
        f"{rec['partial_events_cut']} partial M-cut events)",
        flush=True,
    )
    return rec


def prepare_canvec_stations_sw() -> dict:
    PREP_DIR.mkdir(parents=True, exist_ok=True)
    out_gpkg = PREP_DIR / "canvec_stations_sw.gpkg"
    zip_path = owned("data/screening/raw/2026-11-27/reviewed_infrastructure/canvec_50K_ON_Res_MGT_fgdb.zip")
    with tempfile.TemporaryDirectory(prefix="rez-canvec-sw-") as tmpdir:
        with ZipFile(zip_path) as zf:
            for member in zf.infolist():
                resolved = (Path(tmpdir) / member.filename).resolve()
                if not resolved.is_relative_to(Path(tmpdir).resolve()):
                    raise ValueError(f"Unsafe CanVec entry {member.filename!r}")
            zf.extractall(tmpdir)
        gdb = next(Path(tmpdir).glob("*.gdb"))
        stations = pyogrio.read_dataframe(gdb, layer="transformer_station_2").to_crs(CRS)
    stations = clean_geoms(stations[stations.intersects(SW_HALO_26917)])
    stations.geometry = stations.geometry.intersection(SW_HALO_26917)
    stations = stations[stations.geometry.notna() & ~stations.geometry.is_empty].reset_index(drop=True)

    tmp = out_gpkg.with_suffix(".gpkg.part")
    tmp.unlink(missing_ok=True)
    pyogrio.write_dataframe(stations, tmp, layer="canvec_stations", driver="GPKG")
    tmp.replace(out_gpkg)
    rec = artifact_record(
        out_gpkg,
        feature_count=int(len(stations)),
        area_km2=round(float(stations.geometry.area.sum()) / 1e6, 4),
    )
    print(f"[1A CanVec Stations] {rec['feature_count']:,} station polygons ({rec['area_km2']:.3f} km²)", flush=True)
    return rec


def run_local_preparations() -> dict:
    return {
        "boundary": prepare_sw_boundary(),
        "ggh_agricultural_land_base": prepare_ggh_ag_sw(),
        "orn_major_highways": prepare_orn_major_highways_sw(),
        "canvec_stations": prepare_canvec_stations_sw(),
    }


# ---------------------------------------------------------------------------
# 1B. External Acquisitions
# ---------------------------------------------------------------------------

def download_ontario_pbf() -> dict:
    OSM_DIR.mkdir(parents=True, exist_ok=True)
    dest = OSM_DIR / "ontario-latest.osm.pbf"
    sidecar = dest.with_suffix(".pbf.download.json")
    if dest.exists() and sidecar.exists():
        old = json.loads(sidecar.read_text(encoding="utf-8"))
        if old.get("source_url") == GEOFABRIK_PBF_URL and old.get("bytes") == dest.stat().st_size:
            if old.get("sha256") == sha256(dest):
                print(f"[1B OSM PBF] Reusing verified {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)", flush=True)
                return old

    partial = dest.with_suffix(".pbf.part")
    print(f"[1B OSM PBF] Downloading {GEOFABRIK_PBF_URL} ...", flush=True)
    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(
                GEOFABRIK_PBF_URL,
                headers={"User-Agent": "Ontario-REZ-Capstone-Screening/1.0"},
            )
            h = hashlib.sha256()
            total = 0
            last_report = 0
            with urllib.request.urlopen(req, timeout=300, context=SSL_CTX) as resp:
                expected = int(resp.headers.get("Content-Length") or 0)
                with partial.open("wb") as out:
                    while True:
                        chunk = resp.read(2 * 1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        h.update(chunk)
                        total += len(chunk)
                        if total - last_report >= 100 * 1024 * 1024:
                            pct = f" ({100.0 * total / expected:.0f}%)" if expected else ""
                            print(f"  Downloaded {total / 1e6:.1f} MB{pct} ...", flush=True)
                            last_report = total
                if expected and total != expected:
                    raise RuntimeError(f"Incomplete PBF download: got {total} bytes, expected {expected}")
                rec = {
                    "source_url": GEOFABRIK_PBF_URL,
                    "license": "Open Database Licence (ODbL) 1.0",
                    "retrieved_utc": utc_now(),
                    "path": relative(dest),
                    "bytes": total,
                    "sha256": h.hexdigest(),
                    "http_status": resp.status,
                    "etag": resp.headers.get("ETag"),
                    "last_modified": resp.headers.get("Last-Modified"),
                }
            partial.replace(dest)
            write_json(sidecar, rec)
            print(f"[1B OSM PBF] Saved {dest.name} ({total / 1e6:.1f} MB)", flush=True)
            return rec
        except Exception as exc:
            partial.unlink(missing_ok=True)
            print(f"  PBF download attempt {attempt} failed: {exc}", flush=True)
            if attempt == 3:
                raise
            time.sleep(3 * attempt)
    raise RuntimeError("Unreachable")


class _OGREnvelope(ctypes.Structure):
    _fields_ = [
        ("MinX", ctypes.c_double),
        ("MaxX", ctypes.c_double),
        ("MinY", ctypes.c_double),
        ("MaxY", ctypes.c_double),
    ]


def _load_gdal():
    pkg = Path(pyogrio.__file__).parent
    libs = list((pkg / ".dylibs").glob("libgdal*.dylib"))
    libs += list((pkg.parent / "pyogrio.libs").glob("libgdal*.so*"))
    if not libs:
        raise RuntimeError("Bundled GDAL shared library not found in pyogrio")
    lib = ctypes.CDLL(str(libs[0]))
    c_vp, c_str, c_int, c_uint = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint

    def bind(name, res, args):
        fn = getattr(lib, name)
        fn.restype = res
        fn.argtypes = args
        return fn

    return lib, {
        "GDALAllRegister": bind("GDALAllRegister", None, []),
        "CPLSetConfigOption": bind("CPLSetConfigOption", None, [c_str, c_str]),
        "GDALOpenEx": bind("GDALOpenEx", c_vp, [c_str, c_uint, c_vp, c_vp, c_vp]),
        "GDALClose": bind("GDALClose", None, [c_vp]),
        "GDALDatasetGetNextFeature": bind("GDALDatasetGetNextFeature", c_vp, [c_vp, ctypes.POINTER(c_vp), ctypes.POINTER(ctypes.c_double), c_vp, c_vp]),
        "OGR_L_GetName": bind("OGR_L_GetName", c_str, [c_vp]),
        "OGR_F_Destroy": bind("OGR_F_Destroy", None, [c_vp]),
        "OGR_F_GetGeometryRef": bind("OGR_F_GetGeometryRef", c_vp, [c_vp]),
        "OGR_G_GetEnvelope": bind("OGR_G_GetEnvelope", None, [c_vp, ctypes.POINTER(_OGREnvelope)]),
        "OGR_G_WkbSize": bind("OGR_G_WkbSize", c_int, [c_vp]),
        "OGR_G_ExportToIsoWkb": bind("OGR_G_ExportToIsoWkb", c_int, [c_vp, c_int, c_vp]),
        "OGR_F_GetFieldCount": bind("OGR_F_GetFieldCount", c_int, [c_vp]),
        "OGR_F_GetFieldDefnRef": bind("OGR_F_GetFieldDefnRef", c_vp, [c_vp, c_int]),
        "OGR_Fld_GetNameRef": bind("OGR_Fld_GetNameRef", c_str, [c_vp]),
        "OGR_F_IsFieldSetAndNotNull": bind("OGR_F_IsFieldSetAndNotNull", c_int, [c_vp, c_int]),
        "OGR_F_GetFieldAsString": bind("OGR_F_GetFieldAsString", c_str, [c_vp, c_int]),
    }


def _sw_halo_wgs84_geom_and_grid():
    """Return 5 km-buffered SW Ontario land polygon in EPSG:4326 and a 400x400 fast mask."""
    bnd_gpkg = PREP_DIR / "sw_ontario_boundary.gpkg"
    if not bnd_gpkg.exists():
        prepare_sw_boundary()
    lu = pyogrio.read_dataframe(bnd_gpkg, layer="land_union").to_crs(CRS)
    sw_poly_26917 = shapely.buffer(shapely.union_all(lu.geometry.array), 5000.0)
    sw_poly_wgs84 = gpd.GeoSeries([sw_poly_26917], crs=CRS).to_crs("EPSG:4326").iloc[0]
    minx, miny, maxx, maxy = SW_HALO_WGS84
    n = 400
    dx = (maxx - minx) / n
    dy = (maxy - miny) / n
    tr = from_origin(minx, maxy, dx, dy)
    grid = rasterize([(sw_poly_wgs84, 1)], out_shape=(n, n), transform=tr, all_touched=True, dtype="uint8").astype(bool)
    return sw_poly_26917, sw_poly_wgs84, grid, dx, dy


def verify_wd_osm_completeness(gpkg_path: Path, sw_poly_26917: shapely.Geometry) -> dict:
    """Assert extracted PBF counts inside Wellington-Dufferin (+5 km SW halo) match Nov 28 Overpass baseline."""
    from run_osm_reviewed_pilot import extract_osm_categories

    wd_box = box(520000.0, 4839000.0, 580000.0, 4905000.0)
    wd_cmp = wd_box.intersection(sw_poly_26917)
    wd_osm_path = owned("data/screening/raw/2026-11-28/osm/wellington_dufferin.osm")

    pbf_occ = pyogrio.read_dataframe(gpkg_path, layer="occupied_landuse", bbox=wd_cmp.bounds)
    pbf_occ = pbf_occ[pbf_occ.intersects(wd_cmp)]
    pbf_bldg = pyogrio.read_dataframe(gpkg_path, layer="buildings", bbox=wd_cmp.bounds)
    pbf_bldg = pbf_bldg[pbf_bldg.intersects(wd_cmp)]
    pbf_loc = pyogrio.read_dataframe(gpkg_path, layer="local_roads", bbox=wd_cmp.bounds)
    pbf_loc = pbf_loc[pbf_loc.intersects(wd_cmp)]

    ov = extract_osm_categories(wd_osm_path, wd_cmp)
    ov_bldg = len(ov["buildings"][ov["buildings"].intersects(wd_cmp)])
    ov_occ = len(ov["occupied_landuse"][ov["occupied_landuse"].intersects(wd_cmp)])
    ov_loc = len(ov["local_roads"][ov["local_roads"].intersects(wd_cmp)])

    summary = {
        "wd_box_pbf_buildings": int(len(pbf_bldg)),
        "wd_box_overpass_buildings": int(ov_bldg),
        "wd_buildings_ratio": round(len(pbf_bldg) / max(1, ov_bldg), 4),
        "wd_box_pbf_occupied_landuse": int(len(pbf_occ)),
        "wd_box_overpass_occupied_landuse": int(ov_occ),
        "wd_occupied_ratio": round(len(pbf_occ) / max(1, ov_occ), 4),
        "wd_box_pbf_local_roads": int(len(pbf_loc)),
        "wd_box_overpass_local_roads": int(ov_loc),
        "wd_local_roads_ratio": round(len(pbf_loc) / max(1, ov_loc), 4),
    }
    print(f"  W&D OSM completeness check: {summary}", flush=True)
    if (
        summary["wd_buildings_ratio"] < 0.95
        or summary["wd_occupied_ratio"] < 0.95
        or summary["wd_local_roads_ratio"] < 0.95
    ):
        raise RuntimeError(f"OSM PBF extraction appears incomplete/truncated in Wellington-Dufferin: {summary}")
    return summary


def extract_osm_pbf_sw(force: bool = False) -> dict:
    PREP_DIR.mkdir(parents=True, exist_ok=True)
    pbf_path = OSM_DIR / "ontario-latest.osm.pbf"
    if not pbf_path.exists():
        raise FileNotFoundError(f"Missing {pbf_path}; run OSM PBF download first")
    out_gpkg = PREP_DIR / "osm_sw_ontario.gpkg"
    sidecar = PREP_DIR / "osm_sw_ontario.meta.json"
    pbf_sha = sha256(pbf_path)

    if not force and out_gpkg.exists() and sidecar.exists():
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        if meta.get("pbf_sha256") == pbf_sha and meta.get("gpkg_sha256") == sha256(out_gpkg):
            print(f"[1B OSM Extract] Reusing verified {out_gpkg.name}", flush=True)
            return meta

    sw_poly_26917, _, sw_grid, dx, dy = _sw_halo_wgs84_geom_and_grid()
    grid_h, grid_w = sw_grid.shape
    print(f"[1B OSM Extract] Streaming {pbf_path.name} with GDAL OGR_INTERLEAVED_READING=YES + SW land mask ...", flush=True)
    t0 = time.time()
    lib, fn = _load_gdal()
    fn["GDALAllRegister"]()
    fn["CPLSetConfigOption"](b"OGR_INTERLEAVED_READING", b"YES")
    fn["CPLSetConfigOption"](b"OSM_USE_CUSTOM_INDEXING", b"YES")
    fn["CPLSetConfigOption"](b"OSM_COMPRESS_NODES", b"YES")
    fn["CPLSetConfigOption"](b"OSM_MAX_TMPFILE_SIZE", b"2048")

    ds = fn["GDALOpenEx"](str(pbf_path).encode("utf-8"), 2 | 4, None, None, None)
    if not ds:
        raise RuntimeError(f"GDAL cannot open {pbf_path}")

    minx, miny, maxx, maxy = SW_HALO_WGS84
    WATERWAY_REVIEW = frozenset({"river", "stream", "canal", "drain", "ditch"})

    buffers: dict[str, dict[str, list]] = {
        "occupied_landuse": {"geom": [], "name": [], "osm_category": [], "osm_tag": []},
        "buildings": {"geom": []},
        "aeroway_polygons": {"geom": [], "name": []},
        "water_polygons": {"geom": []},
        "wetland_polygons": {"geom": []},
        "wood_polygons": {"geom": []},
        "power_polygons": {"geom": [], "name": []},
        "major_highways_rail": {"geom": []},
        "local_roads": {"geom": []},
        "aeroway_lines": {"geom": []},
        "power_lines": {"geom": [], "osm_voltage": []},
        "waterways": {"geom": [], "waterway": []},
        "wind_turbines_points": {"geom": []},
        "substation_points": {"geom": []},
        "helipad_points": {"geom": []},
    }
    written_once: set[str] = set()
    counts: dict[str, int] = {k: 0 for k in buffers}
    field_maps: dict[str, dict[str, int]] = {}
    tmp_gpkg = out_gpkg.with_suffix(".part.gpkg")
    tmp_gpkg.unlink(missing_ok=True)
    wkb_buf = ctypes.create_string_buffer(1024 * 1024)

    def flush_layer(name: str) -> None:
        buf = buffers[name]
        n = len(buf["geom"])
        if n == 0:
            return
        geoms = wkb.loads(buf["geom"])
        valid_mask = [g is not None and not g.is_empty for g in geoms]
        data = {k: [v[i] for i, ok in enumerate(valid_mask) if ok] for k, v in buf.items() if k != "geom"}
        valid_geoms = [g for g, ok in zip(geoms, valid_mask) if ok]
        if valid_geoms:
            gdf = gpd.GeoDataFrame(data, geometry=valid_geoms, crs="EPSG:4326").to_crs(CRS)
            gdf = clean_geoms(gdf)
            if name in {"occupied_landuse", "buildings", "aeroway_polygons", "water_polygons", "wetland_polygons", "wood_polygons", "power_polygons"}:
                gdf.geometry = shapely.force_2d(gdf.geometry.array)
                poly_only = []
                for g in gdf.geometry.array:
                    if g.geom_type in {"Polygon", "MultiPolygon"}:
                        poly_only.append(g)
                    elif g.geom_type == "GeometryCollection":
                        ps = [p for p in g.geoms if p.geom_type in {"Polygon", "MultiPolygon"} and not p.is_empty]
                        poly_only.append(shapely.union_all(ps) if ps else None)
                    else:
                        poly_only.append(None)
                gdf["geometry"] = poly_only
                gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].reset_index(drop=True)
            if len(gdf):
                is_append = name in written_once
                pyogrio.write_dataframe(gdf, tmp_gpkg, layer=name, driver="GPKG", geometry_type="Unknown", append=is_append)
                written_once.add(name)
                counts[name] += len(gdf)
        for lst in buf.values():
            lst.clear()

    def export_wkb(geom_ptr) -> bytes | None:
        nonlocal wkb_buf
        sz = fn["OGR_G_WkbSize"](geom_ptr)
        if sz <= 0:
            return None
        if sz > len(wkb_buf):
            wkb_buf = ctypes.create_string_buffer(sz * 2)
        if fn["OGR_G_ExportToIsoWkb"](geom_ptr, 1, wkb_buf) != 0:  # 1 = wkbNDR (little-endian)
            return None
        return ctypes.string_at(wkb_buf, sz)

    def read_field(feat, idx: int) -> str:
        if idx < 0 or not fn["OGR_F_IsFieldSetAndNotNull"](feat, idx):
            return ""
        raw = fn["OGR_F_GetFieldAsString"](feat, idx)
        return raw.decode("utf-8", errors="replace").strip() if raw else ""

    def classify_occ(lu: str, le: str, am: str, to: str, mm: str, mi: str) -> tuple[str, str]:
        ptag = ""
        for k, v in (("landuse", lu), ("leisure", le), ("amenity", am), ("tourism", to), ("man_made", mm), ("military", mi)):
            if v and v != "no":
                ptag = f"{k}={v}"
                break
        if lu == "residential":
            cat = "Residential"
        elif lu in {"commercial", "retail", "industrial", "garages", "depot", "port", "harbour", "construction"}:
            cat = "Commercial & industrial"
        elif (le and le != "no") or lu in {"recreation_ground", "village_green", "winter_sports", "fairground", "allotments"} or (to and to != "no"):
            cat = "Parks, golf & recreation"
        else:
            cat = "Institutional, quarry & other"
        return cat, ptag or "occupied"

    layer_out = ctypes.c_void_p()
    env = _OGREnvelope()
    total_seen = 0
    in_bbox = 0

    try:
        while True:
            feat = fn["GDALDatasetGetNextFeature"](ds, ctypes.byref(layer_out), None, None, None)
            if not feat:
                break
            total_seen += 1
            if total_seen % 2_000_000 == 0:
                print(
                    f"  Scanned {total_seen / 1e6:.1f}M PBF features | SW bbox hits: {in_bbox:,} | "
                    f"buildings: {counts['buildings'] + len(buffers['buildings']['geom']):,} "
                    f"({time.time() - t0:.0f}s)",
                    flush=True,
                )
            try:
                lname = fn["OGR_L_GetName"](layer_out).decode("ascii")
                if lname not in ("points", "lines", "multipolygons"):
                    continue
                geom_ptr = fn["OGR_F_GetGeometryRef"](feat)
                if not geom_ptr:
                    continue
                fn["OGR_G_GetEnvelope"](geom_ptr, ctypes.byref(env))
                if env.MaxX < minx or env.MinX > maxx or env.MaxY < miny or env.MinY > maxy:
                    continue
                ix0 = max(0, int((env.MinX - minx) / dx))
                ix1 = min(grid_w - 1, int((env.MaxX - minx) / dx))
                iy0 = max(0, int((maxy - env.MaxY) / dy))
                iy1 = min(grid_h - 1, int((maxy - env.MinY) / dy))
                if not sw_grid[iy0 : iy1 + 1, ix0 : ix1 + 1].any():
                    continue
                in_bbox += 1

                fmap = field_maps.get(lname)
                if fmap is None:
                    fmap = {}
                    for i in range(fn["OGR_F_GetFieldCount"](feat)):
                        fdefn = fn["OGR_F_GetFieldDefnRef"](feat, i)
                        fname = fn["OGR_Fld_GetNameRef"](fdefn).decode("utf-8")
                        fmap[fname] = i
                    field_maps[lname] = fmap

                ot_idx = fmap.get("other_tags", -1)
                ot_str = read_field(feat, ot_idx) if ot_idx >= 0 else ""

                if lname == "points":
                    mm = read_field(feat, fmap.get("man_made", -1)).lower()
                    if mm != "wind_turbine" and "power" not in ot_str and "aeroway" not in ot_str:
                        continue
                    tags = parse_hstore(ot_str)
                    pw = tags.get("power", "").strip().lower()
                    gs = tags.get("generator:source", "").strip().lower()
                    ae = tags.get("aeroway", "").strip().lower()
                    is_wt = (mm == "wind_turbine") or (pw == "generator" and gs == "wind")
                    is_sub = pw == "substation"
                    is_heli = ae == "helipad"
                    if not (is_wt or is_sub or is_heli):
                        continue
                    wb = export_wkb(geom_ptr)
                    if wb is None:
                        continue
                    if is_wt:
                        buffers["wind_turbines_points"]["geom"].append(wb)
                    if is_sub:
                        buffers["substation_points"]["geom"].append(wb)
                    if is_heli:
                        buffers["helipad_points"]["geom"].append(wb)

                elif lname == "lines":
                    hw = read_field(feat, fmap.get("highway", -1)).lower()
                    rw = read_field(feat, fmap.get("railway", -1)).lower()
                    ww = read_field(feat, fmap.get("waterway", -1)).lower()
                    tags = parse_hstore(ot_str) if ("power" in ot_str or "aeroway" in ot_str or ("railway" in ot_str and not rw)) else {}
                    if not rw:
                        rw = tags.get("railway", "").strip().lower()
                    ae = tags.get("aeroway", "").strip().lower()
                    pw = tags.get("power", "").strip().lower()
                    is_major = (hw in OSM_MAJOR_HIGHWAYS) or (rw in OSM_ACTIVE_RAIL)
                    is_local = hw in OSM_LOCAL_ROADS
                    is_aero = ae in {"runway", "taxiway"}
                    is_pwr = pw in {"line", "cable"}
                    is_ww = ww in WATERWAY_REVIEW
                    if not (is_major or is_local or is_aero or is_pwr or is_ww):
                        continue
                    wb = export_wkb(geom_ptr)
                    if wb is None:
                        continue
                    if is_major:
                        buffers["major_highways_rail"]["geom"].append(wb)
                    if is_local:
                        buffers["local_roads"]["geom"].append(wb)
                    if is_aero:
                        buffers["aeroway_lines"]["geom"].append(wb)
                    if is_pwr:
                        buffers["power_lines"]["geom"].append(wb)
                        buffers["power_lines"]["osm_voltage"].append(tags.get("voltage", "").strip())
                    if is_ww:
                        buffers["waterways"]["geom"].append(wb)
                        buffers["waterways"]["waterway"].append(ww)

                elif lname == "multipolygons":
                    # Fast tag read from dedicated columns + other_tags fallback
                    tags = parse_hstore(ot_str) if ot_str else {}

                    def mp_val(col: str) -> str:
                        idx = fmap.get(col, -1)
                        v = read_field(feat, idx).lower() if idx >= 0 else ""
                        return v or tags.get(col, "").strip().lower()

                    lu = mp_val("landuse")
                    le = mp_val("leisure")
                    am = mp_val("amenity")
                    to = mp_val("tourism")
                    mm = mp_val("man_made")
                    mi = mp_val("military")
                    bd = mp_val("building")
                    ae = mp_val("aeroway")
                    na = mp_val("natural")
                    ww = tags.get("waterway", "").strip().lower()
                    pw = tags.get("power", "").strip().lower()

                    is_occ = (
                        (lu in OSM_EXCLUDED_LANDUSE)
                        or (le in OSM_EXCLUDED_LEISURE)
                        or (am in OSM_EXCLUDED_AMENITY)
                        or (to in OSM_EXCLUDED_TOURISM)
                        or (mm in OSM_EXCLUDED_MAN_MADE)
                        or bool(mi and mi != "no")
                    )
                    is_bldg = bool(bd and bd != "no")
                    is_aero = bool(ae and ae != "no")
                    is_water = (na == "water") or (ww == "riverbank") or (lu in {"reservoir", "basin"})
                    is_wet = na == "wetland"
                    is_wood = (lu == "forest") or (na == "wood")
                    is_pwr = pw in {"substation", "plant", "converter", "compensator", "switchgear", "generator"}

                    if not (is_occ or is_bldg or is_aero or is_water or is_wet or is_wood or is_pwr):
                        continue
                    wb = export_wkb(geom_ptr)
                    if wb is None:
                        continue
                    if is_occ:
                        nm = read_field(feat, fmap.get("name", -1))
                        cat, ptag = classify_occ(lu, le, am, to, mm, mi)
                        buffers["occupied_landuse"]["geom"].append(wb)
                        buffers["occupied_landuse"]["name"].append(nm or f"{cat} ({ptag})")
                        buffers["occupied_landuse"]["osm_category"].append(cat)
                        buffers["occupied_landuse"]["osm_tag"].append(ptag)
                    if is_bldg:
                        buffers["buildings"]["geom"].append(wb)
                    if is_aero:
                        buffers["aeroway_polygons"]["geom"].append(wb)
                        buffers["aeroway_polygons"]["name"].append(read_field(feat, fmap.get("name", -1)))
                    if is_water:
                        buffers["water_polygons"]["geom"].append(wb)
                    if is_wet:
                        buffers["wetland_polygons"]["geom"].append(wb)
                    if is_wood:
                        buffers["wood_polygons"]["geom"].append(wb)
                    if is_pwr:
                        buffers["power_polygons"]["geom"].append(wb)
                        buffers["power_polygons"]["name"].append(read_field(feat, fmap.get("name", -1)))

                for buf_name in list(buffers):
                    if len(buffers[buf_name]["geom"]) >= 50_000:
                        flush_layer(buf_name)
            finally:
                fn["OGR_F_Destroy"](feat)
    finally:
        fn["GDALClose"](ds)

    for buf_name in list(buffers):
        flush_layer(buf_name)

    # Ensure every expected layer exists in tmp_gpkg even if 0 features matched
    for name, buf in buffers.items():
        if name not in written_once:
            cols = {k: pd.Series([], dtype="object") for k in buf if k != "geom"}
            empty_gdf = gpd.GeoDataFrame(cols, geometry=[], crs=CRS)
            pyogrio.write_dataframe(empty_gdf, tmp_gpkg, layer=name, driver="GPKG", append=False)

    tmp_gpkg.replace(out_gpkg)
    elapsed = round(time.time() - t0, 1)
    print(f"[1B OSM Extract] Finished in {elapsed}s ({total_seen:,} scanned, {in_bbox:,} in SW mask): {counts}", flush=True)

    wd_check = verify_wd_osm_completeness(out_gpkg, sw_poly_26917)
    meta = {
        "path": relative(out_gpkg),
        "pbf_source": relative(pbf_path),
        "pbf_sha256": pbf_sha,
        "gpkg_bytes": out_gpkg.stat().st_size,
        "gpkg_sha256": sha256(out_gpkg),
        "elapsed_s": elapsed,
        "scanned_pbf_features": total_seen,
        "sw_bbox_hits": in_bbox,
        "layer_counts": counts,
        "wd_completeness_check": wd_check,
        "extracted_utc": utc_now(),
    }
    write_json(sidecar, meta)
    return meta


def fetch_natural_heritage_sw() -> dict:
    SW_RAW_DIR.mkdir(parents=True, exist_ok=True)
    out_gpkg = SW_RAW_DIR / "natural_heritage_sw_ontario.gpkg"
    sidecar = SW_RAW_DIR / "natural_heritage_sw_ontario.meta.json"
    if out_gpkg.exists() and sidecar.exists():
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        if meta.get("gpkg_sha256") == sha256(out_gpkg):
            print(f"[1B NHS] Reusing verified {out_gpkg.name} ({meta['feature_count']:,} features)", flush=True)
            return meta

    bbox_str = ",".join(map(str, SW_HALO_WGS84))
    pages_dir = SW_RAW_DIR / "natural_heritage_pages"
    id_payload = request_json(
        NHS_URL + "/query",
        {
            "where": "1=1",
            "geometry": bbox_str,
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "returnIdsOnly": "true",
            "f": "json",
        },
        pages_dir / "object_ids.json",
    )
    ids = sorted(int(i) for i in (id_payload.get("objectIds") or []))
    if not ids:
        raise RuntimeError("No Natural Heritage System IDs returned for Southwestern Ontario")
    print(f"[1B NHS] Downloading {len(ids):,} features in batches of 10 ...", flush=True)

    batches = [ids[i : i + 10] for i in range(0, len(ids), 10)]
    features = []

    def fetch_batch(batch: list[int]) -> list[dict]:
        p = pages_dir / f"{batch[0]}-{batch[-1]}-{len(batch)}.geojson"
        page = request_json(
            NHS_URL + "/query",
            {
                "f": "geojson",
                "objectIds": ",".join(map(str, batch)),
                "outFields": "*",
                "returnGeometry": "true",
                "outSR": "4326",
            },
            p,
            post=True,
        )
        rows = page.get("features") or []
        if len(rows) != len(batch):
            raise RuntimeError(f"NHS batch {batch[0]}..{batch[-1]} returned {len(rows)}/{len(batch)}")
        return rows

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(fetch_batch, b) for b in batches]
        for fut in as_completed(futs):
            features.extend(fut.result())

    seen_ids = {int(f["properties"]["OBJECTID"]) for f in features}
    if seen_ids != set(ids):
        raise RuntimeError(f"NHS ObjectID mismatch: expected {len(ids)}, got {len(seen_ids)}")

    fc = {"type": "FeatureCollection", "features": features}
    gdf = gpd.GeoDataFrame.from_features(fc["features"], crs="EPSG:4326").to_crs(CRS)
    gdf = clean_geoms(gdf)
    gdf = gdf[gdf.intersects(SW_HALO_26917)].reset_index(drop=True)
    tmp = out_gpkg.with_suffix(".part.gpkg")
    tmp.unlink(missing_ok=True)
    pyogrio.write_dataframe(gdf, tmp, layer="natural_heritage", driver="GPKG", geometry_type="Unknown")
    tmp.replace(out_gpkg)

    meta = {
        "endpoint": NHS_URL,
        "license": "Open Government Licence – Ontario",
        "path": relative(out_gpkg),
        "gpkg_sha256": sha256(out_gpkg),
        "gpkg_bytes": out_gpkg.stat().st_size,
        "source_object_ids": len(ids),
        "feature_count": len(gdf),
        "retrieved_utc": utc_now(),
    }
    write_json(sidecar, meta)
    print(f"[1B NHS] Saved {len(gdf):,} polygons ({out_gpkg.stat().st_size / 1e6:.1f} MB)", flush=True)
    return meta


def fetch_soil_cli_sw() -> dict:
    SW_RAW_DIR.mkdir(parents=True, exist_ok=True)
    out_gpkg = SW_RAW_DIR / "soil_cli_sw_ontario.gpkg"
    sidecar = SW_RAW_DIR / "soil_cli_sw_ontario.meta.json"
    if out_gpkg.exists() and sidecar.exists():
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        if meta.get("gpkg_sha256") == sha256(out_gpkg):
            print(f"[1B Soil CLI] Reusing verified {out_gpkg.name} ({meta['feature_count']:,} polygons)", flush=True)
            return meta

    pages_dir = SW_RAW_DIR / "soil_cli_pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    _, sw_poly_wgs84, _, _, _ = _sw_halo_wgs84_geom_and_grid()
    minx, miny, maxx, maxy = SW_HALO_WGS84
    xs = np.linspace(minx, maxx, 7)
    ys = np.linspace(miny, maxy, 7)
    tiles = [
        (float(xs[ix]), float(ys[iy]), float(xs[ix + 1]), float(ys[iy + 1]))
        for ix in range(6)
        for iy in range(6)
        if box(float(xs[ix]), float(ys[iy]), float(xs[ix + 1]), float(ys[iy + 1])).intersects(sw_poly_wgs84)
    ]

    all_ids: set[int] = set()
    for t_idx, tb in enumerate(tiles):
        id_res = request_json(
            SOIL_CLI_URL + "/query",
            {
                "where": "1=1",
                "geometry": ",".join(f"{v:.6f}" for v in tb),
                "geometryType": "esriGeometryEnvelope",
                "inSR": "4326",
                "spatialRel": "esriSpatialRelIntersects",
                "returnIdsOnly": "true",
                "f": "json",
            },
            pages_dir / f"sw_tile_{t_idx:02d}_ids.json",
        )
        tids = id_res.get("objectIds") or []
        all_ids.update(int(x) for x in tids)

    ids = sorted(all_ids)
    if not ids:
        raise RuntimeError("No Soil CLI ObjectIDs returned across SW Ontario tiles")
    print(f"[1B Soil CLI] Matched {len(ids):,} unique polygons across {len(tiles)} SW tiles; fetching attributes ...", flush=True)

    out_fields = "OBJECTID,CLI1,CLI2,CLI3,PERCENT1,PERCENT2,PERCENT3"

    def fetch_soil_batch(batch: list[int]) -> list[dict]:
        p = pages_dir / f"{batch[0]}-{batch[-1]}-{len(batch)}.geojson"
        try:
            page = request_json(
                SOIL_CLI_URL + "/query",
                {
                    "f": "geojson",
                    "objectIds": ",".join(map(str, batch)),
                    "outFields": out_fields,
                    "returnGeometry": "true",
                    "outSR": "4326",
                },
                p,
                post=True,
                timeout=150,
            )
            rows = page.get("features") or []
            if page.get("exceededTransferLimit") or len(rows) != len(batch):
                raise RuntimeError(f"Batch mismatch {len(rows)} vs {len(batch)}")
            return rows
        except Exception:
            if len(batch) <= 25:
                raise
            mid = len(batch) // 2
            return fetch_soil_batch(batch[:mid]) + fetch_soil_batch(batch[mid:])

    batches = [ids[i : i + 250] for i in range(0, len(ids), 250)]
    tmp_gpkg = out_gpkg.with_suffix(".part.gpkg")
    tmp_gpkg.unlink(missing_ok=True)
    written = 0
    seen_ids: set[int] = set()
    chunk_features: list[dict] = []

    def flush_soil_chunk(feats: list[dict]) -> None:
        nonlocal written
        if not feats:
            return
        gdf = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326").to_crs(CRS)
        gdf = clean_geoms(gdf)
        if len(gdf):
            pyogrio.write_dataframe(gdf, tmp_gpkg, layer="soil_cli", driver="GPKG", geometry_type="Unknown", append=(written > 0))
            written += len(gdf)
        feats.clear()

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(fetch_soil_batch, b): idx for idx, b in enumerate(batches)}
        done_batches = 0
        for fut in as_completed(futs):
            rows = fut.result()
            done_batches += 1
            for f in rows:
                seen_ids.add(int(f["properties"]["OBJECTID"]))
            chunk_features.extend(rows)
            if len(chunk_features) >= 5000:
                flush_soil_chunk(chunk_features)
            if done_batches % 25 == 0 or done_batches == len(batches):
                print(f"  Soil batches {done_batches}/{len(batches)} ({len(seen_ids):,}/{len(ids):,} IDs)", flush=True)

    flush_soil_chunk(chunk_features)
    if seen_ids != set(ids):
        missing = sorted(set(ids) - seen_ids)
        raise RuntimeError(f"Soil CLI download missing {len(missing)} IDs, e.g. {missing[:5]}")

    tmp_gpkg.replace(out_gpkg)
    meta = {
        "endpoint": SOIL_CLI_URL,
        "license": "Open Government Licence – Ontario",
        "path": relative(out_gpkg),
        "gpkg_sha256": sha256(out_gpkg),
        "gpkg_bytes": out_gpkg.stat().st_size,
        "source_object_ids": len(ids),
        "feature_count": written,
        "out_fields": out_fields,
        "retrieved_utc": utc_now(),
    }
    write_json(sidecar, meta)
    print(f"[1B Soil CLI] Saved {written:,} clean polygons ({out_gpkg.stat().st_size / 1e6:.1f} MB)", flush=True)
    return meta


def fetch_mrdem_slope_sw() -> dict:
    SW_RAW_DIR.mkdir(parents=True, exist_ok=True)
    dtm_path = SW_RAW_DIR / "mrdem30-dtm-sw-ontario.tif"
    slope_path = SW_RAW_DIR / "mrdem30-slope-sw-ontario.tif"
    sidecar = SW_RAW_DIR / "mrdem30-sw-ontario.meta.json"
    if dtm_path.exists() and slope_path.exists() and sidecar.exists():
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        if meta.get("dtm_sha256") == sha256(dtm_path) and meta.get("slope_sha256") == sha256(slope_path):
            print(f"[1B MRDEM] Reusing verified {slope_path.name}", flush=True)
            return meta

    stac = request_json(DEM_STAC, {}, SW_RAW_DIR / "mrdem-stac-item.json")
    dtm_url = stac["assets"]["dtm"]["href"]
    print(f"[1B MRDEM] Streaming 30 m COG window from {dtm_url} ...", flush=True)

    partial_dtm = dtm_path.with_suffix(".partial.tif")
    partial_dtm.unlink(missing_ok=True)
    env_opts = {
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": "tif",
        "GDAL_HTTP_TIMEOUT": "180",
        "GDAL_HTTP_MAX_RETRY": "4",
        "GDAL_HTTP_CAINFO": str(CA_BUNDLE_PATH),
        "CURL_CA_BUNDLE": str(CA_BUNDLE_PATH),
    }
    with rasterio.Env(**env_opts):
        with rasterio.open(dtm_url) as src:
            bounds = transform_bounds(4326, src.crs, *SW_HALO_WGS84, densify_pts=41)
            inv = ~src.transform
            corners = [inv * (x, y) for x in (bounds[0], bounds[2]) for y in (bounds[1], bounds[3])]
            col0 = max(0, math.floor(min(c[0] for c in corners)))
            row0 = max(0, math.floor(min(c[1] for c in corners)))
            col1 = min(src.width, math.ceil(max(c[0] for c in corners)))
            row1 = min(src.height, math.ceil(max(c[1] for c in corners)))
            window = Window(col0, row0, col1 - col0, row1 - row0)
            profile = src.profile.copy()
            profile.update(
                driver="GTiff",
                width=int(window.width),
                height=int(window.height),
                count=1,
                transform=src.window_transform(window),
                tiled=True,
                blockxsize=512,
                blockysize=512,
                compress="deflate",
                predictor=3 if np.issubdtype(np.dtype(src.dtypes[0]), np.floating) else 2,
            )
            with rasterio.open(partial_dtm, "w", **profile) as dst:
                total_blocks = ((int(window.height) + 511) // 512) * ((int(window.width) + 511) // 512)
                done = 0
                for _, blk in dst.block_windows(1):
                    r_win = Window(window.col_off + blk.col_off, window.row_off + blk.row_off, blk.width, blk.height)
                    dst.write(src.read(1, window=r_win), 1, window=blk)
                    done += 1
                    if done % 150 == 0 or done == total_blocks:
                        print(f"  MRDEM COG blocks {done}/{total_blocks}", flush=True)
                dst.update_tags(SOURCE_URL=dtm_url, SCOPE="Southwestern Ontario halo native 30 m DTM")
    partial_dtm.replace(dtm_path)

    print("[1B MRDEM] Deriving slope in degrees strip-by-strip ...", flush=True)
    partial_slope = slope_path.with_suffix(".partial.tif")
    partial_slope.unlink(missing_ok=True)
    with rasterio.open(dtm_path) as src:
        if not src.crs.is_projected:
            raise RuntimeError("MRDEM DTM must be in a projected metric CRS")
        xres, yres = abs(src.transform.a), abs(src.transform.e)
        s_prof = src.profile.copy()
        s_prof.update(dtype="float32", nodata=np.nan, count=1, compress="deflate", predictor=3, tiled=True, blockxsize=512, blockysize=512)
        H, W = src.height, src.width
        strip_h = 1024
        with rasterio.open(partial_slope, "w", **s_prof) as dst:
            for r0 in range(0, H, strip_h):
                r1 = min(H, r0 + strip_h)
                pad_top = min(2, r0)
                pad_bot = min(2, H - r1)
                read_win = Window(0, r0 - pad_top, W, (r1 - r0) + pad_top + pad_bot)
                z = src.read(1, window=read_win, masked=True).filled(np.nan).astype("float64")
                sl = slope_degrees(z, xres, yres)
                # Preserve exact full-raster top/bottom border masking while stitching inner strips seamlessly
                if r0 > 0:
                    pass
                out_slice = sl[pad_top : pad_top + (r1 - r0), :]
                if r0 == 0:
                    out_slice[0, :] = np.nan
                if r1 == H:
                    out_slice[-1, :] = np.nan
                dst.write(out_slice, 1, window=Window(0, r0, W, r1 - r0))
            dst.update_tags(UNITS="degrees", DERIVATION="Central finite difference on MRDEM 30 m DTM")
    partial_slope.replace(slope_path)

    meta = {
        "source_url": dtm_url,
        "license": "Open Government Licence – Canada; includes modified Copernicus DEM data",
        "dtm_path": relative(dtm_path),
        "dtm_sha256": sha256(dtm_path),
        "dtm_bytes": dtm_path.stat().st_size,
        "slope_path": relative(slope_path),
        "slope_sha256": sha256(slope_path),
        "slope_bytes": slope_path.stat().st_size,
        "retrieved_utc": utc_now(),
    }
    write_json(sidecar, meta)
    print(
        f"[1B MRDEM] Saved DTM ({dtm_path.stat().st_size / 1e6:.1f} MB) & Slope ({slope_path.stat().st_size / 1e6:.1f} MB)",
        flush=True,
    )
    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--step",
        choices=["all", "local", "pbf", "osm_extract", "nhs", "soil", "mrdem"],
        default="all",
    )
    parser.add_argument("--force-osm-extract", action="store_true")
    args = parser.parse_args()

    before_map = check_map_unchanged()
    manifest = read_json(MANIFEST_PATH) if MANIFEST_PATH.exists() else {
        "schema_version": 1,
        "study": "Southwestern Ontario",
        "public_sources_only": True,
        "crs": CRS,
        "grid_bounds_26917": list(SW_GRID_BOUNDS),
        "halo_bbox_wgs84": list(SW_HALO_WGS84),
        "local_preparations": {},
        "external_acquisitions": {},
    }

    if args.step in ("all", "local"):
        manifest["local_preparations"] = run_local_preparations()
    if args.step in ("all", "pbf"):
        manifest["external_acquisitions"]["ontario_osm_pbf"] = download_ontario_pbf()
    if args.step in ("all", "osm_extract"):
        manifest["external_acquisitions"]["osm_sw_ontario"] = extract_osm_pbf_sw(force=args.force_osm_extract)
    if args.step in ("all", "nhs"):
        manifest["external_acquisitions"]["natural_heritage"] = fetch_natural_heritage_sw()
    if args.step in ("all", "soil"):
        manifest["external_acquisitions"]["soil_cli"] = fetch_soil_cli_sw()
    if args.step in ("all", "mrdem"):
        manifest["external_acquisitions"]["mrdem_slope"] = fetch_mrdem_slope_sw()

    after_map = check_map_unchanged()
    manifest["updated_utc"] = utc_now()
    manifest["map_protection"] = after_map
    if before_map != after_map:
        raise RuntimeError("Protected map files modified unexpectedly")
    write_json(MANIFEST_PATH, manifest)
    print("Saved SW Ontario manifest:", relative(MANIFEST_PATH), flush=True)


if __name__ == "__main__":
    main()
