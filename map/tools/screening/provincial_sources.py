"""Acquire bounded public inputs for the provincial siting analysis.

Only the new provincial cache/manifest is written. Historical raw inputs are
referenced by verified hash, never copied, modified or deleted. Requests are
resumable and retain their original response bytes and query receipts.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
import time

import requests
from shapely.geometry import shape


PROJECT = Path(__file__).resolve().parents[2]
RAW = PROJECT / "data/screening/raw/2026-11-25/provincial"
MANIFEST = PROJECT / "data/screening/manifests/provincial_sources.json"
OLD_MANIFEST = PROJECT / "data/screening/manifests/vectors.json"
LOCAL = threading.local()
REUSE = ["municipal", "specialty_crops", "hydro_lines", "hydro_sites",
         "clean_generation", "wind_turbines", "ansi", "airports", "reserve"]
BULK_SOURCES = {
    "wetlands": {
        "metadata_url": "https://www.arcgis.com/sharing/rest/content/items/5216a770ef684d2fae8bcc13ee9c4357/info/metadata/metadata.xml",
        "download_url": "https://ws.gisetl.lrc.gov.on.ca/fmedatadownload/Packages/fgdb/WETLAND.zip",
    },
    "streams": {
        "metadata_url": "https://open.canada.ca/data/en/dataset/17bfc1bb-4849-4615-83a4-f7bd1dd21fd2",
        "download_url": "https://ws.gisetl.lrc.gov.on.ca/fmedatadownload/Packages/fgdb/OHNWCRS.zip",
    },
}
BOUNDARY = {
    "id": "ontario_boundary", "title": "Ontario detailed 2026 census cartographic boundary",
    "endpoint": "https://geo.statcan.gc.ca/geo_wa/rest/services/2026/Cartographic_boundary_files/MapServer/0",
    "source": "https://open.canada.ca/data/en/dataset/edf21f3a-33c2-4602-9694-d6e1361692a9",
    "publisher": "Statistics Canada", "license": "Open Government Licence - Canada",
    "license_url": "https://open.canada.ca/en/open-government-licence-canada",
    "where": "PRUID='35'", "batch_size": 1,
    "limitations": [
        "Independent provincial boundary includes unorganized territory; it is not a municipal union.",
        "Detailed cartographic product follows major coastlines; it is not a cadastral/survey boundary or a complete inland-water exclusion layer.",
        "Census geographic reference date 2026-01-01; published 2026-11-18. No additional generalization or geometry repair is applied by this downloader.",
    ],
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(part)
    return value.hexdigest()


def rel(path):
    return str(Path(path).relative_to(PROJECT))


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + ".part")
    part.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    part.replace(path)


def request_json(url, params, path, *, post=False):
    """Never overwrite existing original payloads with a changed/mismatched query."""
    path = Path(path)
    receipt_path = path.with_suffix(path.suffix + ".request.json")
    method = "POST" if post else "GET"
    if path.exists():
        if not receipt_path.exists():
            raise ValueError(f"Existing source payload has no receipt: {path}")
        receipt = json.loads(receipt_path.read_text())
        if (receipt.get("url") != url or receipt.get("params") != params
                or receipt.get("method") != method or receipt.get("sha256") != digest(path)):
            raise ValueError(f"Existing payload/query/hash mismatch; preserved for review: {path}")
        return json.loads(path.read_bytes())
    if not hasattr(LOCAL, "session"):
        LOCAL.session = requests.Session()
    path.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for attempt in range(4):
        try:
            response = LOCAL.session.request(method, url, timeout=(20, 150),
                                             **({"data": params} if post else {"params": params}))
            try:
                response.raise_for_status()
                payload = response.json()
                if "error" in payload:
                    raise ValueError(str(payload["error"]))
            except (ValueError, requests.RequestException):
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
                evidence = path.parent / "failed_responses" / f"{path.name}.{stamp}.body"
                evidence.parent.mkdir(parents=True, exist_ok=True)
                evidence.write_bytes(response.content)
                write_json(evidence.with_suffix(".receipt.json"), {
                    "url": url, "params": params, "method": method, "retrieved_utc": now(),
                    "http_status": response.status_code, "sha256": digest(evidence),
                })
                raise
            part = path.with_suffix(path.suffix + ".part")
            part.write_bytes(response.content)
            receipt = {"url": url, "params": params, "method": method,
                       "retrieved_utc": now(), "http_status": response.status_code,
                       "content_type": response.headers.get("Content-Type"),
                       "etag": response.headers.get("ETag"),
                       "last_modified": response.headers.get("Last-Modified"),
                       "bytes": part.stat().st_size, "sha256": digest(part)}
            write_json(receipt_path, receipt)
            part.replace(path)
            return payload
        except (ValueError, requests.RequestException) as error:
            last = error
            if attempt < 3:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"Public request failed after retries: {url}: {last}")


def validate_ids(features, wanted, field):
    got = [int(f.get("properties", {}).get(field, f.get("id"))) for f in features]
    if len(got) != len(set(got)) or set(got) != set(wanted):
        raise ValueError("Response feature IDs differ from the exact requested batch")
    return got


def summarise(features):
    counts = {"null_geometry_count": 0, "empty_geometry_count": 0, "invalid_geometry_count": 0}
    for feature in features:
        if feature.get("geometry") is None:
            counts["null_geometry_count"] += 1
            continue
        geometry = shape(feature["geometry"])
        counts["empty_geometry_count"] += int(geometry.is_empty)
        counts["invalid_geometry_count"] += int(not geometry.is_valid)
    return counts


def fetch_layer(layer, workers):
    name, endpoint = layer["id"], layer["endpoint"]
    folder = RAW / name
    metadata = request_json(endpoint, {"f": "json"}, folder / "metadata.json")
    oid = metadata.get("objectIdField") or next(f["name"] for f in metadata["fields"] if f["type"] == "esriFieldTypeOID")
    selection = {"f": "json", "where": layer.get("where", "1=1")}
    count = request_json(endpoint + "/query", {**selection, "returnCountOnly": "true"}, folder / "count.json")["count"]
    ids = request_json(endpoint + "/query", {**selection, "returnIdsOnly": "true"}, folder / "object_ids.json").get("objectIds") or []
    ids = sorted(map(int, ids))
    if len(ids) != count or len(set(ids)) != count or not ids:
        raise ValueError(f"{name}: count/ID mismatch or unexpectedly empty selection")
    size = min(layer.get("batch_size", 500), metadata.get("maxRecordCount", 500))
    print(f"{name}: {count:,} features, batches of {size}, {workers} workers", flush=True)

    def page_task(start):
        batch = ids[start:start + size]
        params = {"f": "geojson", "objectIds": ",".join(map(str, batch)),
                  "outFields": "*", "returnGeometry": "true", "outSR": 4326,
                  "returnZ": "true", "returnM": "false"}
        path = folder / "pages" / f"{batch[0]}-{batch[-1]}-{len(batch)}.geojson"
        payload = request_json(endpoint + "/query", params, path, post=True)
        features = payload.get("features", [])
        validate_ids(features, batch, oid)
        if payload.get("exceededTransferLimit") or payload.get("properties", {}).get("exceededTransferLimit"):
            raise ValueError(f"Transfer-limit flag: {path}")
        return {"start": start, "path": rel(path), "sha256": digest(path),
                "features": len(features), "bytes": path.stat().st_size,
                **summarise(features)}

    pages = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(page_task, start) for start in range(0, count, size)]
        for future in as_completed(futures):
            pages.append(future.result())
            if len(pages) % 20 == 0 or len(pages) == len(futures):
                print(f"{name}: {len(pages)}/{len(futures)} verified pages", flush=True)
    pages.sort(key=lambda row: row.pop("start"))
    destination = folder / f"{name}.geojson"
    part = destination.with_suffix(".geojson.part")
    expected = hashlib.sha256()
    stream = None if destination.exists() else part.open("wb")
    def emit(value):
        raw = value.encode("utf-8")
        expected.update(raw)
        if stream is not None:
            stream.write(raw)
    try:
        emit('{"type":"FeatureCollection","features":[')
        comma = False
        for page in pages:
            for feature in json.loads((PROJECT / page["path"]).read_bytes())["features"]:
                if comma:
                    emit(",")
                emit(json.dumps(feature, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
                comma = True
        emit("]}\n")
    finally:
        if stream is not None:
            stream.close()
    if destination.exists():
        if digest(destination) != expected.hexdigest():
            raise ValueError(f"Combined input differs from verified raw pages; original retained: {destination}")
    else:
        part.replace(destination)
    record = {
        "status": "ok", "title": layer["title"], "geojson": rel(destination),
        "sha256": digest(destination), "bytes": destination.stat().st_size,
        "source_url": layer["source"], "endpoint": endpoint,
        "publisher": layer["publisher"], "license": layer["license"],
        "license_url": layer.get("license_url", "https://www.ontario.ca/page/open-government-licence-ontario"),
        "retrieved_utc": json.loads((folder / "metadata.json.request.json").read_text())["retrieved_utc"],
        "feature_count": count, "object_id_field": oid,
        "selection": selection, "query_bbox": None,
        "scope": "Complete publisher Ontario source layer" if name != "ontario_boundary" else "Complete Ontario province feature from detailed 2026 cartographic source",
        "coverage": {"spatial_selection": "full_source" if name != "ontario_boundary" else "PRUID=35", "survey_completeness": "not_established_by_download", "province_wide_query_complete": True},
        "source_spatial_reference": metadata.get("extent", {}).get("spatialReference"),
        "metadata": rel(folder / "metadata.json"), "pages": pages,
        "geometry_processing": "Full attributes and returned vertices; no simplification, quantization, coordinate rounding, clipping or repair; publisher reprojection to EPSG:4326",
        "limitations": layer["limitations"],
    }
    for key in ["null_geometry_count", "empty_geometry_count", "invalid_geometry_count"]:
        record[key] = sum(page[key] for page in pages)
    if name == "ontario_boundary":
        native_path = folder / "native_geometry.esrijson"
        native = request_json(endpoint + "/query", {"f": "json", "objectIds": ",".join(map(str, ids)), "outFields": "*", "returnGeometry": "true", "returnZ": "true", "returnM": "true"}, native_path, post=True)
        if len(native.get("features", [])) != count:
            raise ValueError("Native boundary response count mismatch")
        record["native_geometry"] = {"path": rel(native_path), "sha256": digest(native_path), "spatial_reference": native.get("spatialReference")}
    write_json(folder / "validation.json", record)
    return record


def reuse_inputs(old):
    result = {}
    for key in REUSE:
        row = old["layers"][key]
        path = PROJECT / row["geojson"]
        actual = digest(path)
        if actual != row["sha256"]:
            raise ValueError(f"Historical input hash mismatch, left untouched: {key}")
        result[key] = {k: row[k] for k in ["status", "title", "geojson", "sha256", "bytes", "feature_count", "source_url", "endpoint", "license", "publisher", "retrieved_utc", "scope", "limitations"] if k in row}
        result[key].update({"reused_from_manifest": rel(OLD_MANIFEST), "historical_input_unchanged": True,
                           "coverage": {"province_wide_query_complete": True, "survey_completeness": "not_established_by_download"}})
    return result


def quantify_deferred(catalogue, old):
    evidence = {}
    for key in ["wetlands", "streams"]:
        row = catalogue[key]
        payload = request_json(row["endpoint"] + "/query", {"f": "json", "where": "1=1", "returnCountOnly": "true"}, RAW / "coverage_evidence" / f"{key}_province_count.json")
        sample = old["layers"][key]
        mean = sample["bytes"] / sample["feature_count"]
        estimate = round(mean * payload["count"])
        head_path = RAW / "coverage_evidence" / f"{key}_bulk_head.json"
        if head_path.exists():
            head = json.loads(head_path.read_text())
        else:
            try:
                response = requests.head(BULK_SOURCES[key]["download_url"], timeout=(15, 45), allow_redirects=True)
                head = {"method": "HEAD", "url": BULK_SOURCES[key]["download_url"],
                        "final_url": response.url, "http_status": response.status_code,
                        "headers": dict(response.headers), "retrieved_utc": now(),
                        "archive_downloaded": False}
            except requests.RequestException as error:
                head = {"method": "HEAD", "url": BULK_SOURCES[key]["download_url"],
                        "error": str(error), "retrieved_utc": now(), "archive_downloaded": False}
            write_json(head_path, head)
        evidence[key] = {
            "status": "not_downloaded_province_wide", "source_url": row["source"],
            "province_feature_count": payload["count"], "existing_halo_features": sample["feature_count"],
            "approximate_combined_geojson_bytes": estimate,
            "estimate_basis": "Existing halo bytes/feature times province count; rough planning estimate, not a publisher file size. Raw request retention adds approximately another copy.",
            "existing_halo_geojson": sample["geojson"], "existing_halo_sha256": sample["sha256"],
            "decision": "Do not acquire millions of records solely for coarse province-wide review. Use admitted AAFC cover only for its supported mapped cover checks, retain detailed legal/feature coverage as unknown, and acquire detailed tiles for later site review.",
            "primary_bulk_source": BULK_SOURCES[key],
            "bulk_header_evidence": {"path": rel(head_path), "sha256": digest(head_path), "http_status": head.get("http_status"), "content_length": head.get("headers", {}).get("Content-Length")},
            "bulk_source_discovery": "The publisher's complete native file geodatabase is identified for efficient future acquisition. A bulk export does not fix incompleteness, currency, or legal significance. Smaller OHN cartographic products explicitly intended for display are not substituted for analytical geometry.",
        }
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layers", nargs="*", choices=["ontario_boundary", "built_up", "buildings"], default=["ontario_boundary", "built_up", "buildings"])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--skip-size-probes", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.workers <= 4:
        parser.error("workers must be between 1 and 4")
    catalogue = {r["id"]: r for r in json.loads((PROJECT / "data/catalogue.json").read_text())["layers"]}
    old = json.loads(OLD_MANIFEST.read_text())
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {
        "schema_version": 1, "snapshot_date": "2026-11-25", "public_sources_only": True,
        "historical_sources_preserved": True, "layers": {},
        "coverage_gaps": ["Current agricultural designations", "Current verified technology-specific municipal positions", "Complete classified noise receptors and project parameters", "Detailed ecological significance, flood, aviation, tenure and rights evidence"],
    }
    manifest["layers"].update(reuse_inputs(old))
    manifest["regional_only_inputs"] = {
        key: {"status": "regional_only_not_province_wide", "geojson": row["geojson"],
              "sha256_from_historical_manifest": row["sha256"],
              "source_url": row["source_url"], "scope": row["scope"],
              "query_bbox": row.get("query_bbox"), "limitations": row["limitations"],
              "no_absence_claim_outside_coverage": True}
        for key, row in old["layers"].items()
        if key not in set(REUSE) | {"built_up", "buildings"}
    }
    write_json(MANIFEST, manifest)
    definitions = {"ontario_boundary": BOUNDARY}
    for key in ["built_up", "buildings"]:
        definitions[key] = {**catalogue[key], "limitations": old["layers"][key]["limitations"][:1] + ["Complete source query does not imply all real-world buildings/settlements are mapped or current.", "Not a classified noise-receptor inventory or legal settlement/parcel boundary."], "batch_size": 500}
    for name in args.layers:
        try:
            prior = manifest["layers"].get(name)
            if prior and prior.get("status") == "ok" and digest(PROJECT / prior["geojson"]) == prior["sha256"]:
                print(f"{name}: existing verified provincial snapshot reused", flush=True)
            else:
                manifest["layers"][name] = fetch_layer(definitions[name], args.workers)
        except Exception as error:
            manifest["layers"][name] = {"status": "unavailable", "source_url": definitions[name]["source"], "error": str(error), "recorded_utc": now(), "raw_attempts_preserved": True}
            print(f"{name}: unavailable: {error}", flush=True)
        manifest["updated_utc"] = now()
        write_json(MANIFEST, manifest)
    if not args.skip_size_probes:
        manifest["deferred_large_vectors"] = quantify_deferred(catalogue, old)
    manifest["updated_utc"] = now()
    write_json(MANIFEST, manifest)
    print(f"Manifest: {rel(MANIFEST)}", flush=True)


if __name__ == "__main__":
    main()
