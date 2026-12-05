"""Public geometry evidence for a separately configured review pilot.

No width is assigned to a point or line. Road events are cut at the source's
native M measures; mapped stations are the only polygon footprints here.
Run from this project: python -m tools.screening.acquire_reviewed_infrastructure
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import json
import math
from pathlib import Path
import shutil
import urllib.request
import zipfile

import geopandas as gpd
import pyogrio
from shapely.geometry import LineString, MultiLineString, box

from .common import ROOT, check_map_unchanged, read_json, relative, sha256, utc_now, write_json


DEST = ROOT / "data/screening/raw/2026-11-27/reviewed_infrastructure"
DEFAULT_DEST = DEST
PILOT_BOUNDS = (520000, 4839000, 580000, 4905000)
PILOT = box(*PILOT_BOUNDS)
CRS = "EPSG:26917"
STUDY_NAME = "Wellington–Dufferin"
STUDY_CONFIG = None
ARCHIVE_NAME = "canvec_50K_ON_Res_MGT_fgdb.zip"
CANVEC_URL = "https://ftp.maps.canada.ca/pub/nrcan_rncan/vector/canvec/fgdb/Res_MGT/" + ARCHIVE_NAME
CANVEC_MIRROR = "https://download-telecharger.services.geo.ca/pub/nrcan_rncan/vector/canvec/fgdb/Res_MGT/" + ARCHIVE_NAME
CANVEC_CATALOGUE = "https://open.canada.ca/data/en/dataset/92dbea79-f644-4a62-b25e-8eb993ca0264"
ROADS = ROOT / "data/screening/raw/2026-11-25/additional/roads/native/Non_Sensitive.gdb"
MAJOR_CLASSES = ("Freeway", "Expressway / Highway")


def artifact(path):
    return {"path": relative(path), "sha256": sha256(path), "bytes": path.stat().st_size}


def verify_artifacts(value):
    """Retain completed evidence byte-for-byte while checking its retained files."""
    if isinstance(value, dict):
        if 'path' in value and 'sha256' in value:
            path = ROOT / value['path']
            if not path.is_file() or sha256(path) != value['sha256']:
                raise ValueError('Retained evidence changed: ' + str(path))
        for child in value.values():
            verify_artifacts(child)
    elif isinstance(value, list):
        for child in value:
            verify_artifacts(child)


def configure(study_config=None, bounds=None, output=None, name=None):
    """Keep the original default while allowing independent public-evidence runs."""
    global DEST, PILOT_BOUNDS, PILOT, CRS, STUDY_NAME, STUDY_CONFIG
    if study_config is not None:
        STUDY_CONFIG = (ROOT / study_config).resolve()
        if not STUDY_CONFIG.is_relative_to(ROOT):
            raise ValueError("Study configuration must belong to this project")
        config = read_json(STUDY_CONFIG)
        bounds = config['bounds']
        CRS = config['crs']
        output = config['infrastructure']
        name = config['name']
    if bounds is not None:
        if len(bounds) != 4 or not all(math.isfinite(float(value)) for value in bounds):
            raise ValueError("Four finite metric study bounds are required")
        PILOT_BOUNDS = tuple(float(value) for value in bounds)
        if PILOT_BOUNDS[0] >= PILOT_BOUNDS[2] or PILOT_BOUNDS[1] >= PILOT_BOUNDS[3]:
            raise ValueError("Study bounds are reversed or empty")
        PILOT = box(*PILOT_BOUNDS)
    if output is not None:
        DEST = (ROOT / output).resolve()
        if not DEST.is_relative_to(ROOT):
            raise ValueError("Evidence destination must belong to this project")
        if DEST == DEFAULT_DEST.resolve() and (study_config is not None or bounds is not None):
            raise ValueError("A new study must not overwrite Wellington–Dufferin evidence")
    elif bounds is not None:
        raise ValueError("A separate output is required for new study bounds")
    if name:
        STUDY_NAME = name


def save_geojson(gdf, name):
    path = DEST / name
    # GeoJSON uses WGS84; projected measurements are stored separately.
    path.write_text(gdf.to_crs(4326).to_json(drop_id=True, default=str), encoding="utf-8")
    return {**artifact(path), "feature_count": len(gdf), "crs": "EPSG:4326"}


def prepare_canvec(local_archive=None):
    target = DEST / ARCHIVE_NAME
    if not target.exists():
        if local_archive:
            shutil.copyfile(local_archive, target)
        elif DEST != DEFAULT_DEST and (DEFAULT_DEST / ARCHIVE_NAME).exists():
            # A public province-wide package is retained already; copy it into
            # the new evidence run without touching the earlier run's files.
            shutil.copyfile(DEFAULT_DEST / ARCHIVE_NAME, target)
        else:
            failures = []
            for url in (CANVEC_URL, CANVEC_MIRROR):
                try:
                    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(request, timeout=30) as response:
                        payload = response.read(10_000_001)
                    if len(payload) > 10_000_000:
                        raise ValueError("Unexpectedly large CanVec resources archive")
                    target.write_bytes(payload)
                    break
                except Exception as exc:
                    failures.append(f"{url}: {exc}")
            else:
                raise RuntimeError("; ".join(failures))
    native = DEST / "canvec_native"
    native.mkdir(exist_ok=True)
    with zipfile.ZipFile(target) as archive:
        for entry in archive.infolist():
            resolved = (native / entry.filename).resolve()
            if not resolved.is_relative_to(native.resolve()):
                raise ValueError("Archive entry outside destination")
        archive.extractall(native)
    gdb = next(native.glob("*.gdb"))
    metadata = native / "res_mgt_pna.xml"
    if "Open Government Licence - Canada" not in metadata.read_text(encoding="utf-8"):
        raise ValueError("CanVec package licence evidence missing")
    stations = gpd.read_file(gdb, layer="transformer_station_2").to_crs(CRS)
    stations = stations.loc[stations.intersects(PILOT)].copy()
    stations.geometry = stations.geometry.intersection(PILOT)
    stations["area_m2"] = stations.geometry.area
    stations["evidence_type"] = "mapped_station_polygon"
    stations["current_occupation_verified"] = False
    stations["interpretation"] = "Historical mapped station area; not a surveyed equipment outline"
    derived = save_geojson(stations, "canvec_station_polygons.geojson")
    files = [artifact(f) for f in sorted(native.rglob("*")) if f.is_file()]
    write_json(DEST / "canvec_native_files.json", files)
    return {
        "title": "CanVec 1:50,000 Ontario Resources Management",
        "publisher": "Natural Resources Canada", "source_url": CANVEC_CATALOGUE,
        "download_url": CANVEC_URL, "official_mirror_url": CANVEC_MIRROR,
        "license": "Open Government Licence - Canada",
        "license_url": "https://open.canada.ca/en/open-government-licence-canada",
        "license_evidence": artifact(metadata), "archive": artifact(target),
        "native_files": artifact(DEST / "canvec_native_files.json"),
        "native_data_path": relative(gdb), "layer": "transformer_station_2",
        "package_directory_date": "2019-07-24", "retrieved_utc": utc_now(),
        "pilot_feature_dates": sorted(stations.md_temporal_extent_date_max.unique().tolist()),
        "pilot_stated_horizontal_accuracy_m": sorted(stations.md_horiz_position_accuracy_max.unique().tolist()),
        "derived": derived, "pilot_area_m2": float(stations.area_m2.sum()),
        "geometry_processing": f"Reproject to {CRS}; intersect actual source polygons with pilot; no buffer",
        "limitations": [
            "Feature source dates are recorded separately; the 2019 package date is not an observation date.",
            "A mapped station area is useful historical occupation evidence, not precise individual equipment geometry.",
            "Missing newer stations and later changes remain possible; absence does not establish clearance."
        ],
    }


def native_measured_parts(gdb_path, road_ids):
    """Read M coordinates without pyogrio's intentional loss of M ordinates.

    The same GDAL library bundled with pyogrio supplies its stable public C API.
    We fail rather than substitute a guessed event offset if it is unavailable.
    """
    package = Path(pyogrio.__file__).parent
    libraries = list((package / ".dylibs").glob("libgdal*.dylib"))
    libraries += list((package.parent / "pyogrio.libs").glob("libgdal*.so*"))
    path = str(libraries[0]) if libraries else ctypes.util.find_library("gdal")
    if not path:
        raise RuntimeError("GDAL with native M support is required for partial road events")
    library = ctypes.CDLL(path)
    ptr, string, integer, double = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_double

    def bind(name, result, arguments):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
        return function

    bind("GDALAllRegister", None, [])()
    open_dataset = bind("GDALOpenEx", ptr, [string, integer, ptr, ptr, ptr])
    close_dataset = bind("GDALClose", None, [ptr])
    get_layer = bind("GDALDatasetGetLayerByName", ptr, [ptr, string])
    set_filter = bind("OGR_L_SetAttributeFilter", integer, [ptr, string])
    next_feature = bind("OGR_L_GetNextFeature", ptr, [ptr])
    destroy = bind("OGR_F_Destroy", None, [ptr])
    get_geometry = bind("OGR_F_GetGeometryRef", ptr, [ptr])
    part_count = bind("OGR_G_GetGeometryCount", integer, [ptr])
    part_at = bind("OGR_G_GetGeometryRef", ptr, [ptr, integer])
    point_count = bind("OGR_G_GetPointCount", integer, [ptr])
    get_x = bind("OGR_G_GetX", double, [ptr, integer])
    get_y = bind("OGR_G_GetY", double, [ptr, integer])
    get_m = bind("OGR_G_GetM", double, [ptr, integer])
    field_index = bind("OGR_F_GetFieldIndex", integer, [ptr, string])
    field_double = bind("OGR_F_GetFieldAsDouble", double, [ptr, integer])
    dataset = open_dataset(str(gdb_path).encode(), 4, None, None, None)
    if not dataset:
        raise RuntimeError("Cannot open ORN measured geometry")
    result = {}
    try:
        layer = get_layer(dataset, b"ORN_ROAD_NET_ELEMENT")
        clause = "OGF_ID IN (" + ",".join(str(int(n)) for n in road_ids) + ")"
        if set_filter(layer, clause.encode()) != 0:
            raise RuntimeError("Cannot select ORN measured geometries")
        while feature := next_feature(layer):
            try:
                geometry = get_geometry(feature)
                parts = [part_at(geometry, i) for i in range(part_count(geometry))]
                if not parts:
                    parts = [geometry]
                identifier = int(field_double(feature, field_index(feature, b"OGF_ID")))
                result[identifier] = [
                    [(get_x(part, i), get_y(part, i), get_m(part, i)) for i in range(point_count(part))]
                    for part in parts
                ]
            finally:
                destroy(feature)
    finally:
        close_dataset(dataset)
    if set(result) != set(int(n) for n in road_ids):
        raise ValueError("Not all required measured roads were returned")
    return result


def cut_measured(parts, start, end):
    """Linear interpolation between native source vertices at event M limits."""
    lines = []
    for points in parts:
        current = []
        if not all(math.isfinite(point[2]) for point in points):
            raise ValueError("Non-finite native road measure")
        for a, b in zip(points, points[1:]):
            if b[2] < a[2]:
                raise ValueError("Non-monotone native road measures")
            low, high = max(start, a[2]), min(end, b[2])
            if high <= low or b[2] == a[2]:
                continue
            def interpolate(measure):
                fraction = (measure - a[2]) / (b[2] - a[2])
                return (a[0] + fraction * (b[0] - a[0]), a[1] + fraction * (b[1] - a[1]))
            first, last = interpolate(low), interpolate(high)
            if not current or current[-1] != first:
                current.append(first)
            current.append(last)
        if len(current) >= 2:
            lines.append(LineString(current))
    if not lines:
        raise ValueError("Empty measured road event")
    return MultiLineString(lines)


def prepare_roads():
    # bbox is only a read filter; final output is clipped in the pilot CRS.
    bounds = gpd.GeoSeries([PILOT], crs=CRS).to_crs(4269).total_bounds
    roads = gpd.read_file(ROADS, layer="ORN_ROAD_NET_ELEMENT", bbox=tuple(bounds))
    roads = roads.loc[roads.ROAD_ELEMENT_TYPE == "ROAD ELEMENT"].copy()
    events = pyogrio.read_dataframe(
        ROADS, layer="ORN_ROAD_CLASS",
        where="ROAD_CLASS IN ('Freeway', 'Expressway / Highway')",
    )
    matched = roads.merge(events, left_on="OGF_ID", right_on="ORN_ROAD_NET_ELEMENT_ID", suffixes=("_road", "_event"))
    # A class interval can be recorded in either direction. Retain original
    # FROM/TO values and normalize only the undirected geometry-selection range.
    matched['EVENT_START_M'] = matched[['FROM_MEASURE','TO_MEASURE']].min(axis=1)
    matched['EVENT_END_M'] = matched[['FROM_MEASURE','TO_MEASURE']].max(axis=1)
    matched['event_measure_reversed'] = matched.FROM_MEASURE > matched.TO_MEASURE
    reversed_events = matched.loc[matched.event_measure_reversed]
    partial = matched.loc[(matched.EVENT_START_M.abs() > 0.001) | ((matched.EVENT_END_M - matched.LENGTH).abs() > 0.01)]
    measured = native_measured_parts(ROADS, partial.OGF_ID.unique()) if len(partial) else {}
    geometry = []
    for row in matched.itertuples():
        if row.EVENT_START_M < 0 or row.EVENT_END_M <= row.EVENT_START_M or row.EVENT_END_M > row.LENGTH + 0.01:
            raise ValueError(f"Invalid ORN event interval: {row.EVENT_ID}")
        geometry.append(cut_measured(measured[int(row.OGF_ID)], row.EVENT_START_M, row.EVENT_END_M)
                        if int(row.OGF_ID) in measured else row.geometry)
    matched.geometry = geometry
    matched = matched.to_crs(CRS)
    matched.geometry = matched.geometry.intersection(PILOT)
    matched = matched.loc[~matched.geometry.is_empty].copy()
    matched["segment_length_m"] = matched.geometry.length
    matched["evidence_type"] = "major_highway_centreline_only"
    matched["corridor_width_known"] = False
    matched["event_segmentation"] = "Native M coordinates; interpolate at FROM_MEASURE / TO_MEASURE; then clip"
    info = save_geojson(matched, "major_highway_class_segments.geojson")
    manifest = read_json(ROOT / "data/screening/manifests/additional_sources.json")["layers"]["roads"]
    return {
        "title": "ORN major-road class events — " + STUDY_NAME,
        "source_url": manifest.get("source_url"), "download_url": manifest.get("download_url"),
        "license": manifest.get("license"), "publisher": manifest.get("publisher"),
        "source_data_path": relative(ROADS), "source_archive_sha256": manifest.get("archive_sha256"),
        "event_table": "ORN_ROAD_CLASS", "geometry_table": "ORN_ROAD_NET_ELEMENT",
        "source_manifest": artifact(ROOT / "data/screening/manifests/additional_sources.json"),
        "included_classes": list(MAJOR_CLASSES), "derived": info,
        "partial_events_cut_at_native_measures": len(partial),
        "partial_event_ids": [int(n) for n in partial.EVENT_ID],
        "reversed_event_endpoints_normalized": len(reversed_events),
        "reversed_event_ids": [int(n) for n in reversed_events.EVENT_ID],
        "length_km": float(matched.segment_length_m.sum() / 1000),
        "limitations": ["Centreline only: no road occupation or ROW width is inferred.",
                        "No local roads, arterial roads, ramps or generic MTO jurisdiction are automatically included.",
                        "A raster cell crossed by this line may be labelled unresolved geometry; that cell is not a mapped corridor footprint."],
    }


def prepare_cached_assets():
    manifest_path = ROOT / "data/screening/manifests/provincial_sources.json"
    source_manifest = read_json(manifest_path)["layers"]
    outputs = {}
    for name in ("hydro_sites", "hydro_lines", "wind_turbines", "clean_generation"):
        source = ROOT / f"data/screening/raw/2026-11-25/vectors/{name}/{name}.geojson"
        frame = gpd.read_file(source).to_crs(CRS)
        frame = frame.loc[frame.intersects(PILOT)].copy()
        frame.geometry = frame.geometry.intersection(PILOT)
        frame["evidence_type"] = "route_only" if name == "hydro_lines" else "location_only"
        frame["equipment_or_corridor_footprint_known"] = False
        item = source_manifest[name]
        outputs[name] = {
            "source": artifact(source), "source_url": item.get("source_url"),
            "license": item.get("license"), "publisher": item.get("publisher"),
            "source_manifest": artifact(manifest_path),
            "derived": save_geojson(frame, name + "_pilot.geojson"),
            "limitations": ["No occupied footprint or wider corridor can be reconstructed from these coordinates alone.",
                            "Inventory age and incomplete coverage mean absence is not clearance."],
        }
        if name == "clean_generation":
            outputs[name]["limitations"].append("These are project representative points, not necessarily equipment locations; do not interpret them as surveyed occupied ground.")
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canvec-archive", type=Path, help="Existing official downloaded archive to copy into this project")
    parser.add_argument("--study-config", type=Path, help="Separate study bounds, name, CRS and infrastructure destination")
    parser.add_argument("--bounds", nargs=4, type=float, help="Metric xmin ymin xmax ymax in EPSG:26917, with --output")
    parser.add_argument("--output", type=Path, help="Independent evidence destination inside this project")
    parser.add_argument("--name", help="Human-readable study name")
    args = parser.parse_args()
    if args.study_config and any(value is not None for value in (args.bounds,args.output,args.name)):
        parser.error("Use --study-config or individual overrides, not both")
    configure(args.study_config, args.bounds, args.output, args.name)
    baseline = check_map_unchanged()
    DEST.mkdir(parents=True, exist_ok=True)
    completed = DEST / 'infrastructure_manifest.json'
    if completed.exists():
        saved = read_json(completed)
        if tuple(saved['bounds']) != PILOT_BOUNDS or saved['analysis_crs'] != CRS:
            raise ValueError('Completed infrastructure extent differs; choose a new output destination')
        verify_artifacts(saved)
        verify_artifacts(read_json(ROOT / saved['canvec_stations']['native_files']['path']))
        print(json.dumps({'manifest':relative(completed),'reused_unchanged':True,
                          'station_polygons':saved['canvec_stations']['derived']['feature_count'],
                          'major_road_events':saved['major_highways']['derived']['feature_count']},indent=2))
        return
    canvec = prepare_canvec(args.canvec_archive)
    roads = prepare_roads()
    assets = prepare_cached_assets()
    result = {
        "schema_version": 1, "created_utc": utc_now(), "public_sources_only": True,
        "scope": "Separate " + STUDY_NAME + " pilot", "bounds": list(PILOT_BOUNDS), "analysis_crs": CRS,
        "study_configuration": artifact(STUDY_CONFIG) if STUDY_CONFIG else None,
        "source_date_is_not_download_date": True,
        "canvec_stations": canvec, "major_highways": roads, "existing_asset_evidence": assets,
        "openstreetmap_lookup": {
            "status": "not_acquired", "source_url": "https://www.openstreetmap.org/copyright",
            "license": "Open Database Licence 1.0", "lookup_date": "2026-11-27",
            "attempts": ([
                {"endpoint": "https://overpass-api.de/api/interpreter", "result": "HTTP 406"},
                {"endpoint": "https://overpass.kumi.systems/api/interpreter", "result": "Read timeout"},
                {"endpoint": "https://overpass.private.coffee/api/interpreter", "result": "Read timeout"}
            ] if STUDY_CONFIG is None and STUDY_NAME == "Wellington–Dufferin" else []),
            "interpretation": "No OSM geometry applied. A failed or unattempted lookup is not evidence of absent assets."
        },
        "gaps": [
            {"rule": "Major highway occupied corridor", "available": "Class-segmented ORN centreline", "missing": "Verified occupied/ROW polygon widths"},
            {"rule": "Transmission corridor", "available": "Historic LIO line routes", "missing": "Verified corridor polygons and newer line coverage"},
            {"rule": "Turbine and equipment footprints", "available": f"{assets['wind_turbines']['derived']['feature_count']} cached turbine coordinates within pilot", "missing": "Foundation/equipment polygons; rotor diameter is not a footprint"},
            {"rule": "Stations/substations", "available": f"{canvec['derived']['feature_count']} historical CanVec station polygons plus cached points", "missing": "Current equipment outlines and newer stations"},
            {"rule": "Generation equipment", "available": f"{assets['clean_generation']['derived']['feature_count']} project representative coordinates", "missing": "Verified occupied equipment polygons; project area is not occupied ground"}
        ],
        "additional_public_evidence": ([
            {"url": "https://dufferinwindpower.ca/technical-details/", "finding": "Operator describes 230kV line and project/switching stations; confirms newer infrastructure exists beyond historic inventory, but page is not a georeferenced footprint dataset."},
            {"url": "https://www.rds.oeb.ca/CMWebDrawer/Record/409979/File/document", "finding": "Public approved Dufferin transmission route map; no inferred width or traced survey polygon applied."},
            {"url": "https://services8.arcgis.com/qu8yojONWhklwVA3/ArcGIS/rest/services/Wellington_County_Base_Data_view/FeatureServer/1", "finding": "Public Wellington roads are polylines, not occupation polygons."}
        ] if STUDY_CONFIG is None and STUDY_NAME == "Wellington–Dufferin" else []),
        "unchanged_map_before": baseline, "unchanged_map_after": check_map_unchanged(),
    }
    write_json(DEST / "infrastructure_manifest.json", result)
    print(json.dumps({"manifest": relative(DEST / "infrastructure_manifest.json"),
                      "station_polygons": canvec["derived"]["feature_count"],
                      "major_road_events": roads["derived"]["feature_count"],
                      "partial_road_events": roads["partial_events_cut_at_native_measures"],
                      "cached_asset_counts": {key: value["derived"]["feature_count"] for key, value in assets.items()}}, indent=2))


if __name__ == "__main__":
    main()
