"""Refresh public Ontario context polygons for the REZ display.

Requires Python, geopandas, pyogrio, requests, and Shapely 2. Install the build
dependencies in a local environment. Run with an output directory and optional
--source-dir containing the three already-downloaded publisher files.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile

import geopandas as gpd
import requests
from shapely import get_parts, make_valid, set_precision, simplify
from shapely.geometry import MultiPolygon, mapping, shape


GGH_METADATA = ("https://www.arcgis.com/sharing/rest/content/items/dcd2ec8a0da34f3fae280103a46b6a63"
                "/info/metadata/metadata.xml?format=default&output=html")
GGH_ZIP = "https://ws.gisetl.lrc.gov.on.ca/fmedatadownload/Packages/AgriculturalLandBaseGGH.zip"
LIO = "https://ws.lioservices.lrc.gov.on.ca/arcgis2/rest/services/LIO_OPEN_DATA"
MUNICIPALITY_FIELDS = (
    "OBJECTID", "MUNICIPAL_NAME", "MUNICIPAL_NAME_SHORTFORM", "MUNICIPAL_TYPE",
    "MUNICIPAL_AREA_EXTENT_TYPE", "UPPER_TIER_MUNICIPALITY", "MUNID", "MAH_CODE", "OGF_ID",
)
SPECIALTY_FIELDS = ("OBJECTID", "CROP_LAND_DESIGNATION", "OGF_ID")
VECTOR_SOURCES = {
    "municipal": {
        "file": "municipal-simplified.geojson", "target": "ontario-municipalities-land.geojson",
        "layer": f"{LIO}/LIO_Open03/MapServer/14",
        "catalogue": "https://data.ontario.ca/en/dataset/lower-tier-and-single-tier-municipal-boundaries",
        "fields": MUNICIPALITY_FIELDS,
        "offset": 0.001,
        "exclude": {"MUNICIPAL_AREA_EXTENT_TYPE": "Water"}
    },
    "specialty": {
        "file": "specialty-simplified.geojson", "target": "greenbelt-specialty-crops.geojson",
        "layer": f"{LIO}/LIO_Open06/MapServer/19",
        "catalogue": "https://data.ontario.ca/en/dataset/greenbelt-specialty-crop-areas",
        "fields": SPECIALTY_FIELDS,
        "offset": 0.0001,
        "exclude": {},
    },
}


def download(url, path, params=None):
    with requests.get(url, params=params, stream=True, timeout=(10, 90)) as response:
        response.raise_for_status()
        with path.open("wb") as output:
            for chunk in response.iter_content(65536):
                output.write(chunk)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def polygon_only(geometry):
    if geometry.geom_type in {"Polygon", "MultiPolygon"} and not geometry.is_empty:
        return geometry
    if geometry.geom_type == "GeometryCollection":
        parts = [polygon_only(child) for child in get_parts(geometry)]
        polygons = [polygon for child in parts if child is not None for polygon in get_parts(child)]
        if polygons:
            return polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)
    return None


def valid_polygon(geometry):
    repaired = False
    if not geometry.is_valid:
        geometry = make_valid(geometry)
        repaired = True
    geometry = polygon_only(geometry)
    if geometry is not None and not geometry.is_valid:
        geometry = polygon_only(make_valid(geometry))
        repaired = True
    return geometry, repaired


def clean_geometry(geometry, precisions):
    polygon, repaired = valid_polygon(geometry)
    if polygon is None:
        return None, repaired
    for precision in precisions:
        candidate = polygon_only(set_precision(polygon, precision))
        if candidate is not None and candidate.is_valid:
            return candidate, repaired
    return polygon, repaired


def json_coordinates(coords, precision):
    if len(coords) and isinstance(coords[0], (int,float)):
        return tuple(round(value, precision) for value in coords)
    return tuple(json_coordinates(part, precision) for part in coords)


def display_mapping(geometry, decimals):
    geojson = mapping(geometry)
    geojson["coordinates"] = json_coordinates(geojson["coordinates"], decimals)
    candidate = shape(geojson)
    if candidate.is_valid and not candidate.is_empty:
        return geojson
    return mapping(geometry)


def feature(geometry, properties, decimals):
    return {"type": "Feature", "geometry": display_mapping(geometry, decimals), "properties": properties}


def write_features(path, features, record):
    path.write_text(json.dumps({"type":"FeatureCollection","features":features},
                               ensure_ascii=False,separators=(",",":"))+"\n", encoding="utf-8")
    record["feature_count"] = len(features)
    record["snapshot_file"] = path.name
    record["snapshot_sha256"] = digest(path)
    record["snapshot_bytes"] = path.stat().st_size
    return record


def prepare_ggh(source, output):
    archive = source / "AgriculturalLandBaseGGH.zip"
    if not archive.is_file():
        download(GGH_ZIP, archive)
    geodatabase = "Agricultural_Land_Base.gdb"
    with tempfile.TemporaryDirectory() as extracted, ZipFile(archive) as zipped:
        for member in zipped.namelist():
            parts = Path(member).parts
            if len(parts) != 2 or parts[0] != geodatabase or not parts[1].startswith(("a", "gdb", "timestamps")):
                raise ValueError(f"Unexpected geodatabase archive member {member!r}.")
            zipped.extract(member, extracted)
        raw = gpd.read_file(Path(extracted) / geodatabase, layer="Agricultural_Land_Base_GGH",
                            columns=["Identification","Shape_Area"], fid_as_index=True)
    fixed = 0
    native = []
    for index, geom in raw.geometry.items():
        polygon, repaired = valid_polygon(geom)
        if polygon is None:
            raise ValueError(f"Invalid agricultural parcel {index}.")
        fixed += repaired
        native.append(simplify(polygon, 20, preserve_topology=True))
    projected = gpd.GeoSeries(native, index=raw.index, crs=raw.crs).to_crs(4326)
    output_features = []
    projected_repaired = 0
    for source_id, geom in projected.items():
        display, repaired = clean_geometry(geom, (0.000001, 0.0000001))
        if display is None:
            raise ValueError(f"Cannot build agricultural display feature {source_id}.")
        projected_repaired += repaired
        fields = raw.loc[source_id]
        output_features.append(feature(display, {
            "OBJECTID": int(source_id), "LAND_TYPE": fields["Identification"],
            "MAPPED_AREA_HA": round(float(fields["Shape_Area"]) / 10000, 2)
        },6))
    assert len(output_features) == len(raw)
    return write_features(output/"agricultural-land-base-ggh-2018.geojson",output_features,{
        "catalogue":GGH_METADATA,"download":GGH_ZIP,"source_geodatabase_layer":"Agricultural_Land_Base_GGH",
        "source_archive_sha256":digest(archive),"designation_field":"Identification",
        "release":"2018-02-09","licence":"Open Government Licence – Ontario",
        "generalization":"20 metres in source CRS, topology-preserving; WGS84 coordinates",
        "source_geometry_repairs":fixed,"projected_geometry_repairs":projected_repaired,
        "category_counts":dict(Counter(item["properties"]["LAND_TYPE"] for item in output_features)),
    })


def prepare_arcgis(source, output, info):
    file = source / info["file"]
    layer = info["layer"]
    params = {
        "f":"geojson","where":"1=1","outFields":",".join(info["fields"]),"outSR":4326,
        "returnGeometry":"true","maxAllowableOffset":info["offset"],"geometryPrecision":5,
        "orderByFields":"OBJECTID ASC","resultRecordCount":1000,
    }
    if not file.is_file():
        download(layer+"/query",file,params)
    data = json.loads(file.read_text())
    if data.get("exceededTransferLimit") or data.get("properties",{}).get("exceededTransferLimit"):
        raise ValueError(f"Paging required for {layer}.")
    rows = data["features"]
    if len(rows)>=params["resultRecordCount"]:
        raise ValueError(f"Verify returned feature count for {layer}.")
    output_features = []
    repaired_count = 0
    for row in rows:
        props = row["properties"]
        if any(props.get(name)==value for name,value in info["exclude"].items()):
            continue
        geom, repaired = clean_geometry(shape(row["geometry"]), (0.00001,0.000001))
        if geom is None:
            raise ValueError(f"Cannot build display feature {props['OBJECTID']} from {layer}.")
        repaired_count += repaired
        properties = {name:props[name] for name in info["fields"]}
        output_features.append(feature(geom,properties,5))
    return write_features(output/info["target"],output_features,{
        "catalogue":info["catalogue"],"layer":layer,"query_url":requests.Request("GET",layer+"/query",params=params).prepare().url,
        "licence":"Open Government Licence – Ontario","source_feature_count":len(rows),
        "excluded_properties":info["exclude"],"source_response_sha256":digest(file),
        "display_geometry_repairs":repaired_count,
        **({"unique_municipal_ids":len({row["properties"]["MUNID"] for row in output_features})} if info["exclude"] else {}),
    })


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--source-dir",type=Path)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        source=args.source_dir or Path(scratch)
        records={"agri_base_ggh":prepare_ggh(source,args.output)}
        for name,info in VECTOR_SOURCES.items():
            records[name]=prepare_arcgis(source,args.output,info)
    manifest={
        "prepared_utc":datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider":"Geospatial Ontario / Ontario Ministry of Agriculture, Food and Agribusiness",
        "layers":records,
    }
    (args.output/"public_context_provenance.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    print(json.dumps(manifest,indent=2,ensure_ascii=False))


if __name__=="__main__":
    main()
