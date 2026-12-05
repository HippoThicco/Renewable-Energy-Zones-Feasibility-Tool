"""Download public, unsimplified vectors for the REZ analytical pilot.

Original HTTP responses and exact request parameters are retained beside each
combined GeoJSON. This is separate from the published map's display snapshots.
Run with Python plus requests, geopandas, pyogrio and Shapely installed.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import threading
import time
from zipfile import ZipFile

import geopandas as gpd
import requests
from shapely.geometry import box, shape


PROJECT = Path(__file__).resolve().parents[2]
TASK_DATE = "2026-11-25"
PILOT_BBOX = [-80.75, 43.70, -80.0, 44.30]
HALO_BBOX = [-81.15, 43.30, -79.60, 44.70]
MANIFEST = PROJECT / "data/screening/manifests/vectors.json"
RAW = PROJECT / f"data/screening/raw/{TASK_DATE}/vectors"
_THREAD_LOCAL = threading.local()
FULL_PROVINCE = {
    "municipal", "specialty_crops", "hydro_lines", "hydro_sites",
    "clean_generation", "wind_turbines", "airports", "reserve", "ansi",
}
WHERE = {
    "hydro_lines": "CLASS_SUBTYPE_NUM IN (1114,1429)",
    "hydro_sites": "CLASS_SUBTYPE_NUM=1115",
    "clean_generation": "PROVTERR='ON'",
}
LIMITATIONS = {
    "municipal": ["Boundaries describe jurisdiction, not municipal support. WCO wind-opposition classifications are not added to this analytical source."],
    "soil_cli": ["Soil capability is not a municipal prime-agricultural-area designation. Survey coverage may be incomplete."],
    "hydro_lines": ["Mapped geography does not establish voltage, interconnection suitability or available capacity."],
    "hydro_sites": ["Mapped station geography does not establish interconnection role, voltage or capacity."],
    "clean_generation": ["Historical 2016–2019 point inventory; points do not establish plant footprints or available capacity."],
    "wind_turbines": ["Inventory points are not turbine site certificates, complete noise receptors or current development boundaries."],
    "protected": ["Protected/conserved designations have different legal effects; conservative screening exclusions are study assumptions."],
    "wetlands": ["Mapped wetland absence does not establish field-verified absence; significance and adjacent-land rules require review."],
    "water": ["Source is mapped hydrography, not surveyed shoreline or complete local hydrologic assessment."],
    "streams": ["Line geometry does not establish channel width, banks, flood extent or crossing permissions."],
    "ansi": ["Candidate and confirmed designations must be distinguished; absence is not ecological clearance."],
    "natural_heritage": ["System boundaries are broad planning context; specific features and restrictions require review."],
    "roads": ["Centreline geometry is not road right-of-way width or heavy-haul suitability."],
    "built_up": ["A mapped built-up extent is not a parcel-level development assessment."],
    "buildings": ["Public mapped buildings are not a complete or verified noise-receptor inventory; use/occupancy requires review."],
    "airports": ["Airport geometry is not an obstacle limitation surface, radar consultation zone or verified operational footprint."],
    "crown": ["Policy areas are not land availability or tenure. Consult the policy identified by POLICY_IDENT and applicable overlays."],
    "reserve": ["Reserve boundaries do not delimit Indigenous rights, interests, consultation obligations or consent."],
    "specialty_crops": ["Check current official-plan designations and project-specific LT2 requirements; avoid double counting overlapping agricultural datasets."],
}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(path):
    h = sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def relative(path):
    return str(Path(path).relative_to(PROJECT))


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def request_json(url, params, output, *, post=False):
    """Retain exact response bytes plus a query/hash receipt; reuse valid pages."""
    output = Path(output)
    receipt_path = output.with_suffix(output.suffix + ".request.json")
    method = "POST" if post else "GET"
    if output.exists() and receipt_path.exists():
        receipt = json.loads(receipt_path.read_text())
        if (receipt.get("url") == url and receipt.get("params") == params
                and receipt.get("method") == method
                and receipt.get("sha256") == digest(output)):
            payload = json.loads(output.read_bytes())
            if "error" not in payload:
                return payload
    last = None
    if not hasattr(_THREAD_LOCAL, "session"):
        _THREAD_LOCAL.session = requests.Session()
    for attempt in range(4):
        try:
            kwargs = {"data" if post else "params": params}
            response = _THREAD_LOCAL.session.request(method, url, timeout=(15, 120), **kwargs)
            response.raise_for_status()
            payload = response.json()
            if "error" in payload:
                raise ValueError(f"Publisher returned {payload['error']}")
            output.parent.mkdir(parents=True, exist_ok=True)
            temporary = output.with_suffix(output.suffix + ".part")
            temporary.write_bytes(response.content)
            temporary.replace(output)
            atomic_json(receipt_path, {
                "url": url, "method": method, "params": params,
                "retrieved_utc": utc_now(), "http_status": response.status_code,
                "content_type": response.headers.get("Content-Type"),
                "etag": response.headers.get("ETag"),
                "last_modified": response.headers.get("Last-Modified"),
                "bytes": output.stat().st_size, "sha256": digest(output),
            })
            return payload
        except (requests.RequestException, ValueError) as exc:
            last = exc
            if attempt < 3:
                time.sleep(1 + attempt)
    raise RuntimeError(f"{url}: {last}")


def verify_feature_ids(features, requested, oid_field):
    actual = [f.get("properties", {}).get(oid_field, f.get("id")) for f in features]
    # Some publishers serialize the object id as a floating point JSON number.
    actual = [int(v) if v is not None else None for v in actual]
    if len(actual) != len(set(actual)):
        raise ValueError("Duplicate feature IDs in source response")
    if set(actual) != set(requested):
        missing = sorted(set(requested) - set(actual))
        unexpected = sorted(set(actual) - set(requested), key=str)
        raise ValueError(f"Incomplete source batch: missing {missing[:8]}, unexpected {unexpected[:8]}")


def geometry_summary(features):
    types = {}
    invalid = null = empty = 0
    bbox = None
    for feature in features:
        if feature.get("geometry") is None:
            null += 1
            continue
        geometry = shape(feature["geometry"])
        types[geometry.geom_type] = types.get(geometry.geom_type, 0) + 1
        invalid += not geometry.is_valid
        empty += geometry.is_empty
        if not geometry.is_empty:
            bounds = geometry.bounds
            bbox = list(bounds) if bbox is None else [min(bbox[0], bounds[0]), min(bbox[1], bounds[1]), max(bbox[2], bounds[2]), max(bbox[3], bounds[3])]
    return {"geometry_types": types, "invalid_geometry_count": invalid,
            "null_geometry_count": null, "empty_geometry_count": empty,
            "actual_geometry_bbox": bbox}


def date_ranges(features, metadata):
    """Record published attribute dates without equating them to survey currency."""
    output = {}
    for field in metadata.get("fields", []):
        if field.get("type") != "esriFieldTypeDate":
            continue
        name = field["name"]
        values = [f.get("properties", {}).get(name) for f in features]
        numbers = [float(v) for v in values if isinstance(v, (int, float))]
        dates = [v for v in values if isinstance(v, str) and v]
        entry = {"non_null_count": len(numbers) + len(dates), "null_count": len(values) - len(numbers) - len(dates)}
        if numbers:
            try:
                entry.update({"minimum_utc": datetime.fromtimestamp(min(numbers) / 1000, timezone.utc).isoformat(),
                              "maximum_utc": datetime.fromtimestamp(max(numbers) / 1000, timezone.utc).isoformat()})
            except (ValueError, OverflowError, OSError):
                entry.update({"minimum_raw": min(numbers), "maximum_raw": max(numbers)})
        if dates:
            entry.update({"minimum_source_text": min(dates), "maximum_source_text": max(dates)})
        output[name] = entry
    return output


def base_record(layer):
    return {
        "title": layer["title"], "source_url": layer["source"],
        "endpoint": layer["endpoint"], "license": layer["license"],
        "publisher": layer["publisher"], "retrieved_utc": utc_now(),
        "limitations": LIMITATIONS.get(layer["id"], []).copy(),
    }


def fetch_arcgis(layer, batch_size=150):
    name, url = layer["id"], layer["endpoint"]
    if name in {"municipal", "natural_heritage"}:
        # A small number of very detailed northern polygons exceed the gateway's
        # response limit in ordinary 100-record batches.
        batch_size = min(batch_size, 10)
    folder = RAW / name
    folder.mkdir(parents=True, exist_ok=True)
    metadata = request_json(url, {"f": "json"}, folder / "metadata.json")
    oid = metadata.get("objectIdField") or next(f["name"] for f in metadata["fields"] if f["type"] == "esriFieldTypeOID")
    bbox = None if name in FULL_PROVINCE else HALO_BBOX
    selection = {"where": WHERE.get(name, "1=1"), "f": "json"}
    if bbox:
        selection.update({"geometry": ",".join(map(str, bbox)), "geometryType": "esriGeometryEnvelope",
                          "inSR": 4326, "spatialRel": "esriSpatialRelIntersects"})
    count_result = request_json(url + "/query", {**selection, "returnCountOnly": "true"}, folder / "count.json")
    id_result = request_json(url + "/query", {**selection, "returnIdsOnly": "true"}, folder / "object_ids.json")
    ids = sorted(int(i) for i in (id_result.get("objectIds") or []))
    if len(ids) != len(set(ids)) or len(ids) != count_result["count"]:
        raise ValueError(f"{name}: count/IDs mismatch, {count_result.get('count')} vs {len(ids)}")
    print(f"{name}: source matched {len(ids)} records", flush=True)
    features = []
    pages = []
    for start in range(0, len(ids), batch_size):
        batch = ids[start:start + batch_size]
        query = {"f": "geojson", "objectIds": ",".join(map(str, batch)),
                 "outFields": "*", "returnGeometry": "true", "outSR": 4326,
                 "returnZ": "true", "returnM": "false"}
        page_path = folder / "pages" / f"{batch[0]}-{batch[-1]}-{len(batch)}.geojson"
        page = request_json(url + "/query", query, page_path, post=True)
        rows = page.get("features", [])
        verify_feature_ids(rows, batch, oid)
        if page.get("exceededTransferLimit") or page.get("properties", {}).get("exceededTransferLimit"):
            raise ValueError(f"{name}: publisher transfer-limit flag on complete ID batch")
        features.extend(rows)
        pages.append({"path": relative(page_path), "sha256": digest(page_path), "features": len(rows)})
    verify_feature_ids(features, ids, oid)
    # No geometry simplification, clipping, rounding or repair is applied here.
    destination = folder / f"{name}.geojson"
    compact = json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n"
    destination.write_text(compact, encoding="utf-8")
    record = base_record(layer)
    record.update({
        "status": "ok", "geojson": relative(destination), "sha256": digest(destination),
        "bytes": destination.stat().st_size, "feature_count": len(features),
        "query_bbox": bbox, "pilot_bbox": PILOT_BBOX,
        "scope": "Ontario source layer / Ontario attribute selection" if bbox is None else "Publisher envelope selection around pilot halo; whole source features retained; exact clipping required in preparation",
        "source_count_verified": len(ids), "object_id_field": oid,
        "source_selection": selection, "crs": "EPSG:4326",
        "source_spatial_reference": metadata.get("extent", {}).get("spatialReference"),
        "source_geometry_type": metadata.get("geometryType"),
        "publisher_copyright": metadata.get("copyrightText"),
        "source_time_info": metadata.get("timeInfo"),
        "source_editing_info": metadata.get("editingInfo"),
        "published_date_fields": date_ranges(features, metadata),
        "currency_note": "Retrieval date is not survey/current-condition date. Attribute date ranges describe their named source fields only; completeness and currency still require review.",
        "metadata": relative(folder / "metadata.json"),
        "metadata_sha256": digest(folder / "metadata.json"), "pages": pages,
        "transformation": "Publisher full-resolution WGS84 query; outFields=*; no maxAllowableOffset or geometryPrecision; no clipping, rounding or repairs. M measures not requested; Z requested.",
        **geometry_summary(features),
    })
    if bbox:
        record["limitations"].append("Only the specified query halo is cached; do not interpret absence outside it as feature absence.")
        record["limitations"].append("A publisher may expand an envelope when projecting it into its source CRS; exact geometry clipping must occur in preparation.")
    if record["invalid_geometry_count"] or record["null_geometry_count"]:
        record["limitations"].append("Raw geometry defects are retained; the preparation step must account for repairs or unusable records.")
    atomic_json(folder / "record.json", record)
    # Preserve all original source responses, including earlier batch attempts.
    # Data acquisition never deletes raw inputs or unreferenced response pages.
    print(f"{name}: saved {len(features)} full-resolution features, {record['bytes']:,} bytes", flush=True)
    return name, record


def download_archive(url, output):
    receipt_path = output.with_suffix(output.suffix + ".request.json")
    if output.exists() and receipt_path.exists():
        receipt = json.loads(receipt_path.read_text())
        if receipt.get("url") == url and receipt.get("sha256") == digest(output):
            return
    with requests.get(url, stream=True, timeout=(15, 180)) as response:
        response.raise_for_status()
        temporary = output.with_suffix(output.suffix + ".part")
        with temporary.open("wb") as handle:
            for chunk in response.iter_content(1024 * 1024):
                handle.write(chunk)
        temporary.replace(output)
        atomic_json(receipt_path, {"url": url, "retrieved_utc": utc_now(),
                                  "sha256": digest(output), "bytes": output.stat().st_size,
                                  "etag": response.headers.get("ETag"),
                                  "last_modified": response.headers.get("Last-Modified")})


def fetch_agriculture(layer):
    folder = RAW / layer["id"]
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / "AgriculturalLandBaseGGH.zip"
    download_archive(layer["endpoint"], archive)
    item_url = "https://www.arcgis.com/sharing/rest/content/items/dcd2ec8a0da34f3fae280103a46b6a63"
    metadata = request_json(item_url, {"f": "json"}, folder / "metadata.json")
    with tempfile.TemporaryDirectory(prefix="rez-ggh-native-") as scratch:
        with ZipFile(archive) as zipped:
            for member in zipped.infolist():
                parts = Path(member.filename).parts
                if member.filename.startswith("/") or ".." in parts or not parts or parts[0] != "Agricultural_Land_Base.gdb":
                    raise ValueError(f"Unexpected archive path {member.filename!r}")
                zipped.extract(member, scratch)
        native = gpd.read_file(Path(scratch) / "Agricultural_Land_Base.gdb", layer="Agricultural_Land_Base_GGH", fid_as_index=True)
    source_crs = str(native.crs)
    projected = native.to_crs(4326)
    selected = projected.loc[projected.intersects(box(*HALO_BBOX))].copy()
    selected["source_fid"] = selected.index.astype(int)
    # Preserve complete intersecting polygons. No display simplification or clipping.
    destination = folder / "agricultural_land_base.geojson"
    destination.write_text(selected.to_json(na="null", show_bbox=False, drop_id=False) + "\n", encoding="utf-8")
    features = json.loads(destination.read_text())["features"]
    record = base_record(layer)
    record.update({
        "status": "ok", "geojson": relative(destination), "sha256": digest(destination),
        "bytes": destination.stat().st_size, "feature_count": len(features),
        "source_feature_count": len(native), "source_spatial_reference": source_crs,
        "crs": "EPSG:4326", "source_archive": relative(archive),
        "source_archive_sha256": digest(archive), "source_archive_bytes": archive.stat().st_size,
        "source_layer": "Agricultural_Land_Base_GGH", "designation_field": "Identification",
        "query_bbox": HALO_BBOX, "pilot_bbox": PILOT_BBOX,
        "scope": "2018 Greater Golden Horseshoe source; GeoJSON contains whole features intersecting pilot halo; full native GDB retained in ZIP",
        "release": "2018-02-09", "metadata": relative(folder / "metadata.json"),
        "metadata_sha256": digest(folder / "metadata.json"),
        "source_metadata_modified": metadata.get("modified"),
        "transformation": "Native GDB read with all attributes; reprojected to EPSG:4326; intersects-halo selection only; no simplification, rounding, geometry repair or clipping.",
        "limitations": ["2018 Greater Golden Horseshoe planning snapshot, not current municipal official-plan confirmation.",
                        "Candidate agricultural classes are not automatically confirmed prime agricultural designations.",
                        "Outside the source's coverage, absent polygons do not mean agriculture is unrestricted.",
                        "A gap between mapped polygons does not independently establish land-use permission."],
        **geometry_summary(features),
    })
    atomic_json(folder / "record.json", record)
    print(f"agricultural_land_base: saved {len(features)} of {len(native)} original polygons; archive {archive.stat().st_size:,} bytes", flush=True)
    return layer["id"], record


def cached_record(layer):
    path = RAW / layer["id"] / "record.json"
    if not path.exists():
        return None
    record = json.loads(path.read_text())
    target = PROJECT / record.get("geojson", "missing")
    if record.get("status") != "ok" or not target.is_file() or record.get("sha256") != digest(target):
        return None
    for page in record.get("pages", []):
        source = PROJECT / page["path"]
        if not source.is_file() or digest(source) != page["sha256"]:
            return None
    for field, checksum in [("metadata", "metadata_sha256"), ("source_archive", "source_archive_sha256")]:
        if record.get(field) and record.get(checksum):
            source = PROJECT / record[field]
            if not source.is_file() or digest(source) != record[checksum]:
                return None
    return record


def main():
    global RAW
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layers", nargs="+", help="Subset of catalogue vector IDs; default all 20 vector layers")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--snapshot-date", default=TASK_DATE,
                        help="YYYY-MM-DD snapshot folder; choose a new date for a refresh, preserving previous downloads")
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    try:
        if datetime.strptime(args.snapshot_date, "%Y-%m-%d").strftime("%Y-%m-%d") != args.snapshot_date:
            raise ValueError("date format")
    except ValueError:
        parser.error("--snapshot-date must be YYYY-MM-DD")
    RAW = PROJECT / f"data/screening/raw/{args.snapshot_date}/vectors"
    catalogue = json.loads((PROJECT / "data/catalogue.json").read_text())
    layers = [l for l in catalogue["layers"] if l["type"] not in {"raster", "imageServer", "wms"}]
    if args.layers:
        missing = set(args.layers) - {l["id"] for l in layers}
        if missing:
            parser.error(f"Unknown vector layers {sorted(missing)}")
        layers = [l for l in layers if l["id"] in args.layers]
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {
        "schema_version": 1, "pilot": "Wellington–Dufferin", "pilot_bbox": PILOT_BBOX,
        "download_halo_bbox": HALO_BBOX, "public_sources_only": True, "layers": {},
        "note": "Local raw analytical cache; published map is unchanged. Scope is per layer, not a claim of complete Ontario coverage.",
    }
    manifest["updated_utc"] = utc_now()
    failed = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as executor:
        futures = {}
        for layer in layers:
            cached = cached_record(layer)
            if cached:
                manifest["layers"][layer["id"]] = cached
                print(f"{layer['id']}: verified cached file", flush=True)
                continue
            job = executor.submit(fetch_agriculture, layer) if layer["id"] == "agricultural_land_base" else executor.submit(fetch_arcgis, layer, args.batch_size)
            futures[job] = layer
        atomic_json(MANIFEST, manifest)
        for job in as_completed(futures):
            layer = futures[job]
            try:
                name, record = job.result()
            except Exception as exc:
                name = layer["id"]
                record = {**base_record(layer), "status": "unavailable", "error": f"{type(exc).__name__}: {exc}", "query_bbox": None if name in FULL_PROVINCE else HALO_BBOX}
                failed.append(name)
                print(f"{name}: FAILED {record['error']}", flush=True)
            manifest["layers"][name] = record
            manifest["updated_utc"] = utc_now()
            atomic_json(MANIFEST, manifest)
    print(json.dumps({"manifest": relative(MANIFEST), "ok": sum(v["status"] == "ok" for v in manifest["layers"].values()), "failed_this_run": failed}), flush=True)
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
