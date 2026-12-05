"""Retain complete native public water, wetland and protected-area inputs.

Writes only the new additional acquisition cache/manifest. Source ZIPs, native
geodatabases, exact requests and metadata are retained; no display simplification
or legal classification is introduced. Large archives are streamed and resumable.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from zipfile import ZipFile

import geopandas as gpd
import pyogrio
import requests

from provincial_sources import request_json, digest, write_json, now


PROJECT = Path(__file__).resolve().parents[2]
RAW = PROJECT / "data/screening/raw/2026-11-25/additional"
MANIFEST = PROJECT / "data/screening/manifests/additional_sources.json"
LIO = "https://ws.lioservices.lrc.gov.on.ca/arcgis2/rest/services/LIO_OPEN_DATA/"
FGDB = "https://ws.gisetl.lrc.gov.on.ca/fmedatadownload/Packages/fgdb/"
ON_LICENSE = "Open Government Licence - Ontario"
DEFINITIONS = {
    "water": {
        "title": "Ontario Hydro Network complete waterbody polygons", "archive_url": FGDB + "OHNWBDY.zip",
        "endpoint": LIO + "LIO_Open01/MapServer/25",
        "source_url": "https://open.canada.ca/data/en/dataset/423655e0-2bb8-4dc2-a1ec-6d7b25915d18",
        "metadata_url": "https://www.arcgis.com/sharing/rest/content/items/22bab3c9f37a4dd0845eb89e7b247a9f/info/metadata/metadata.xml",
        "license": ON_LICENSE, "publisher": "Geospatial Ontario",
        "limitations": ["Complete source hydrography is not a surveyed shoreline or proof of every water feature.", "Preserve WATERBODY_TYPE, PERMANENCY and accuracy attributes; no arbitrary shoreline setback is inferred."],
    },
    "protected": {
        "title": "CPCAD complete Ontario protected and conserved areas",
        "endpoint": "https://maps-cartes.ec.gc.ca/arcgis/rest/services/CWS_SCF/CPCAD/MapServer/0",
        "source_url": "https://open.canada.ca/data/en/dataset/6c343726-1e92-451a-876a-76e17d398a1c",
        "license": "Open Government Licence - Canada", "publisher": "Environment and Climate Change Canada",
        "where": "LOC=9", "batch_size": 10,
        "limitations": ["CPCAD December2025 reporting snapshot; current designation and exceptions still require applicable-rule review.", "PA/OECM, interim, delisted and management distinctions are retained. Membership alone is not a universal construction prohibition.", "Ontario attribute selection LOC=9 retains all matching native geometry and attributes; no spatial simplification or clipping."],
    },
    "conservation_reserves": {
        "title": "Ontario Conservation Reserve Regulated", "archive_url": FGDB + "CONRVREG.zip",
        "endpoint": LIO + "LIO_Open03/MapServer/2",
        "source_url": "https://open.canada.ca/data/en/dataset/5fb7cb08-f91e-4cb5-bd71-4cfd84db91e1",
        "license": ON_LICENSE, "publisher": "Government of Ontario",
        "limitations": ["Regulated conservation reserve geometry; proposed components, applicable legislation and exceptions require separate interpretation."],
    },
    "provincial_parks": {
        "title": "Ontario Provincial Park Regulated", "archive_url": FGDB + "PROVPREG.zip",
        "endpoint": LIO + "LIO_Open03/MapServer/4",
        "source_url": "https://open.canada.ca/data/en/dataset/f04ea1cf-0821-4d65-8613-8dabfd1e94de",
        "metadata_url": "https://www.arcgis.com/sharing/rest/content/items/c5191fcd8a944eaf91920b4ed914825a/info/metadata/metadata.xml",
        "license": ON_LICENSE, "publisher": "Government of Ontario",
        "limitations": ["Retain all regulated park classes and attributes. Applicable prohibitions and exceptions require separate component-specific interpretation."],
    },
    "wetlands": {
        "title": "Ontario complete native wetlands", "archive_url": FGDB + "WETLAND.zip",
        "endpoint": LIO + "LIO_Open01/MapServer/15",
        "source_url": "https://data.ontario.ca/en/dataset/wetlands",
        "metadata_url": "https://www.arcgis.com/sharing/rest/content/items/5216a770ef684d2fae8bcc13ee9c4357/info/metadata/metadata.xml",
        "license": ON_LICENSE, "publisher": "Geospatial Ontario",
        "limitations": ["Publisher explicitly states not all wetlands are identified and mapped; no feature is not field-verified absence.", "Evaluated/unevaluated, significance, coastal, type and protection attributes are retained; not every wetland is a legal no-go."],
    },
    "roads": {
        "title": "Ontario Road Network complete native Road Net Element", "archive_url": FGDB + "ORNELEM.zip",
        "endpoint": LIO + "LIO_Open09/MapServer/0",
        "source_url": "https://open.canada.ca/data/en/dataset/c8719fa7-f09c-46fa-a928-f13dd3b613e5",
        "metadata_url": "https://www.arcgis.com/sharing/rest/content/items/2fd52bccdb77479da0133c86545503f8/info/metadata/metadata.xml",
        "primary_geometry_type": "LineString",
        "license": ON_LICENSE, "publisher": "Geospatial Ontario",
        "limitations": ["Road centerlines are not paved road boundaries or legal rights-of-way; core geometry has no width field.", "Native related tables are retained, including classification, lane count and road surface. Lane counts must not be converted to assumed legal widths.", "A centerline-intersection screening exclusion requires an explicit conservative study rule, not an access-distance score or asserted statutory setback."],
    },
    "building_symbols": {
        "title": "Ontario Building as Symbol complete native point inventory", "archive_url": FGDB + "BUILDSYM.zip",
        "endpoint": LIO + "LIO_Open01/MapServer/33",
        "source_url": "https://open.canada.ca/data/en/dataset/11c718a8-ee14-45b8-a89f-5ea9720abeb7",
        "catalogue_url": "https://data.ontario.ca/dataset/building-as-symbol",
        "primary_geometry_type": "Point",
        "license": ON_LICENSE, "publisher": "Geospatial Ontario",
        "limitations": ["Publisher catalogue date range is 1977-01-01 to 2011-11-11; retrieval date does not make this a current building census.", "Symbolized structures have no side larger than 50 m at 1:20,000 or 30 m at 1:10,000. Structures below 50 square metres are omitted unless a point of orientation.", "Points may represent buildings or other permanent landmarks, including tanks and towers. They do not establish present occupancy, dwelling use, legal noise receptors or footprint extents.", "Province-wide acquisition covers the complete available publisher inventory, not every real-world building. Any screening buffer is an explicit study proxy, not clearance from applicable noise requirements."],
    },
}


def rel(path):
    return str(Path(path).relative_to(PROJECT))


def retained_text(url, destination):
    destination = Path(destination)
    receipt = destination.with_suffix(destination.suffix + ".request.json")
    if destination.exists():
        data = json.loads(receipt.read_text())
        if data["url"] != url or data["sha256"] != digest(destination):
            raise ValueError(f"Retained metadata changed: {destination}")
        return {"path": rel(destination), "sha256": data["sha256"]}
    response = requests.get(url, timeout=(20, 90))
    response.raise_for_status()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(response.content)
    write_json(receipt, {"url": url, "method": "GET", "retrieved_utc": now(), "http_status": response.status_code,
                         "headers": dict(response.headers), "sha256": digest(destination), "bytes": destination.stat().st_size})
    return {"path": rel(destination), "sha256": digest(destination)}


def archive_download(url, destination):
    destination = Path(destination)
    receipt_path = destination.with_suffix(destination.suffix + ".request.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        receipt = json.loads(receipt_path.read_text())
        if receipt["url"] != url or digest(destination) != receipt["sha256"]:
            raise ValueError(f"Retained archive mismatch, left untouched: {destination}")
        print(f"Reusing verified archive {destination.name}", flush=True)
        return receipt
    head_path = destination.with_suffix(destination.suffix + ".head.json")
    if head_path.exists():
        head = json.loads(head_path.read_text())
    else:
        response = requests.head(url, timeout=(20, 90), allow_redirects=True)
        response.raise_for_status()
        head = {"url": url, "final_url": response.url, "http_status": response.status_code,
                "headers": dict(response.headers), "retrieved_utc": now()}
        write_json(head_path, head)
    size = int(head["headers"].get("Content-Length", "0"))
    free = shutil.disk_usage(destination.parent).free
    if size and free <= size:
        raise OSError(f"Insufficient disk for the archive: {free} free, {size} required")
    part = destination.with_suffix(destination.suffix + ".part")
    print(f"Downloading {destination.name}: advertised {size / 1e9:.3f} GB; {free / 1e9:.1f} GB free", flush=True)
    history = []
    history_path = destination.with_suffix(destination.suffix + ".transfer.json")
    if history_path.exists():
        history = json.loads(history_path.read_text())
    for attempt in range(6):
        offset = part.stat().st_size if part.exists() else 0
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
            if head["headers"].get("ETag"):
                headers["If-Range"] = head["headers"]["ETag"]
            elif head["headers"].get("Last-Modified"):
                headers["If-Range"] = head["headers"]["Last-Modified"]
        try:
            if size and offset == size:
                break
            with requests.get(url, headers=headers, stream=True, timeout=(20, 120)) as response:
                response.raise_for_status()
                if offset and response.status_code != 206:
                    raise ValueError("Server did not honor resume; retained partial is preserved for review")
                if offset and not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                    raise ValueError("Unexpected resume Content-Range; retained partial is preserved")
                item = {"started_utc": now(), "url": url, "request_headers": headers,
                        "http_status": response.status_code, "response_headers": dict(response.headers), "starting_offset": offset}
                history.append(item)
                write_json(history_path, history)
                last_notice = time.monotonic()
                with part.open("ab" if offset else "wb") as stream:
                    for block in response.iter_content(4 * 1024 * 1024):
                        stream.write(block)
                        if time.monotonic() - last_notice >= 20:
                            print(f"{destination.name}: {stream.tell() / 1e9:.3f}/{size / 1e9:.3f} GB", flush=True)
                            last_notice = time.monotonic()
                item["completed_utc"] = now()
                item["ending_offset"] = part.stat().st_size
                write_json(history_path, history)
            if size and part.stat().st_size != size:
                raise ValueError(f"Archive length differs: {part.stat().st_size} versus {size}")
            break
        except (requests.RequestException, ValueError) as error:
            if history:
                history[-1]["error"] = str(error)
                write_json(history_path, history)
            if isinstance(error, ValueError) and ("resume" in str(error) or "Content-Range" in str(error)):
                raise
            if attempt == 5:
                raise
            time.sleep(min(2 ** attempt, 16))
    # Read every member and check its CRC before promoting the full archive.
    with ZipFile(part) as archive:
        failed = archive.testzip()
        if failed:
            raise ValueError(f"ZIP CRC failure in {failed}; source retained")
    receipt = {"url": url, "method": "GET", "retrieved_utc": now(), "sha256": digest(part),
               "bytes": part.stat().st_size, "head_evidence": rel(head_path), "transfer_evidence": rel(history_path),
               "zip_crc_verified": True}
    write_json(receipt_path, receipt)
    part.replace(destination)
    return receipt


def unpack_archive(archive_path, folder):
    receipt_path = folder / "native_files.json"
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text())
        for row in receipt["files"]:
            path = PROJECT / row["path"]
            if not path.exists() or digest(path) != row["sha256"]:
                raise ValueError(f"Existing native source file mismatch, preserved: {path}")
        return receipt
    with ZipFile(archive_path) as archive:
        infos = [member for member in archive.infolist() if not member.is_dir()]
        required = sum(member.file_size for member in infos)
        free = shutil.disk_usage(folder).free
        if required >= free:
            raise OSError(f"Insufficient disk for native archive: {required} required, {free} free")
        rows = []
        for member in infos:
            path = (folder / "native" / member.filename).resolve()
            if not path.is_relative_to((folder / "native").resolve()) or ((member.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError("Unsafe archive member path/type")
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                # A previous interrupted extraction is verified against the ZIP,
                # never silently replaced or removed.
                existing = digest(path)
                expected = hashlib.sha256()
                with archive.open(member) as source:
                    for block in iter(lambda: source.read(4 * 1024 * 1024), b""):
                        expected.update(block)
                if existing != expected.hexdigest():
                    raise ValueError(f"Partial existing native file requires review: {path}")
            else:
                temporary = path.with_name(path.name + ".extracting")
                with archive.open(member) as source, temporary.open("wb") as target:
                    shutil.copyfileobj(source, target, length=4 * 1024 * 1024)
                temporary.replace(path)
            rows.append({"path": rel(path), "bytes": path.stat().st_size, "sha256": digest(path), "archive_member": member.filename, "zip_crc32": member.CRC})
    receipt = {"archive": rel(archive_path), "archive_sha256": digest(archive_path), "uncompressed_bytes": required,
               "files": rows, "geometry_processing": "None; exact decompressed native archive members"}
    write_json(receipt_path, receipt)
    return receipt


def metadata_for(key, definition, folder):
    metadata = request_json(definition["endpoint"], {"f": "json"}, folder / "service_metadata.json")
    where = definition.get("where", "1=1")
    count = request_json(definition["endpoint"] + "/query", {"f": "json", "where": where, "returnCountOnly": "true"}, folder / "service_count.json")["count"]
    extra = None
    if definition.get("metadata_url"):
        try:
            extra = retained_text(definition["metadata_url"], folder / "publisher_metadata.xml")
        except requests.RequestException as error:
            extra = {"status": "unavailable", "url": definition["metadata_url"], "error": str(error)}
    if definition.get("catalogue_url"):
        catalogue = retained_text(definition["catalogue_url"], folder / "publisher_catalogue.html")
        extra = {"metadata": extra, "catalogue": catalogue}
    return metadata, count, extra


def native_archive_layer(key, definition):
    folder = RAW / key
    folder.mkdir(parents=True, exist_ok=True)
    metadata, service_count, extra = metadata_for(key, definition, folder)
    archive = folder / definition["archive_url"].rsplit("/", 1)[1]
    receipt = archive_download(definition["archive_url"], archive)
    extracted = unpack_archive(archive, folder)
    geodatabases = sorted((folder / "native").rglob("*.gdb"))
    if not geodatabases:
        raise ValueError(f"No native file geodatabase in {archive}")
    layers = []
    tables = []
    for gdb in geodatabases:
        for layer, geometry_type in pyogrio.list_layers(gdb):
            info = pyogrio.read_info(gdb, layer=layer)
            entry = {"data_path": rel(gdb), "layer": layer,
                     "feature_count": int(info["features"]), "crs": info["crs"],
                     "geometry_type": info["geometry_type"], "fields": list(info["fields"]),
                     "bounds": list(info["total_bounds"]) if info.get("total_bounds") is not None else None}
            (tables if geometry_type is None else layers).append(entry)
    candidates = layers
    if definition.get("primary_geometry_type"):
        candidates = [r for r in layers if definition["primary_geometry_type"] in r["geometry_type"]]
    if len(candidates) != 1:
        raise ValueError(f"Expected one primary spatial source layer, found {candidates}")
    selected = candidates[0]
    record = {"status": "ok", "title": definition["title"], "format": "OpenFileGDB",
              **selected, "native_layers": layers, "native_tables": tables, "archive": rel(archive), "archive_sha256": receipt["sha256"],
              "archive_bytes": receipt["bytes"], "native_files_manifest": rel(folder / "native_files.json"),
              "native_files_manifest_sha256": digest(folder / "native_files.json"),
              "source_url": definition["source_url"], "download_url": definition["archive_url"],
              "license": definition["license"], "publisher": definition["publisher"],
              "retrieved_utc": receipt["retrieved_utc"], "scope": "Complete native publisher Ontario archive; no regional clipping",
              "coverage": {"province_wide_source_acquired": True, "real_world_completeness": "not_implied"},
              "service_feature_count_at_retrieval": service_count,
              "archive_count_matches_service": selected["feature_count"] == service_count,
              "metadata": rel(folder / "service_metadata.json"), "publisher_metadata": extra,
              "geometry_processing": "None; native geometry, attributes and available source spatial indexes retained",
              "limitations": definition["limitations"].copy()}
    if not record["archive_count_matches_service"]:
        record["limitations"].append("Archive and live-service counts differ; retained complete versions may have different extraction times. Do not describe archive as an exact live-service snapshot.")
    write_json(folder / "validation.json", record)
    print(f"READY {key}: {selected['feature_count']:,} features, {selected['data_path']} [{selected['layer']}]", flush=True)
    return record


def protected_layer(definition):
    key = "protected"
    folder = RAW / key
    folder.mkdir(parents=True, exist_ok=True)
    metadata, count, extra = metadata_for(key, definition, folder)
    endpoint = definition["endpoint"]
    where = definition["where"]
    ids = sorted(request_json(endpoint + "/query", {"f": "json", "where": where, "returnIdsOnly": "true"}, folder / "object_ids.json")["objectIds"])
    if len(ids) != count or len(set(ids)) != count:
        raise ValueError("Protected count and ObjectID list disagree")
    oid = metadata.get("objectIdField") or next(f["name"] for f in metadata["fields"] if f["type"] == "esriFieldTypeOID")
    size = definition["batch_size"]
    print(f"Protected Ontario: {count:,} features, native CRS {metadata.get('extent', {}).get('spatialReference')}", flush=True)
    def page(start):
        batch = ids[start:start + size]
        path = folder / "pages" / f"{batch[0]}-{batch[-1]}-{len(batch)}.esrijson"
        data = request_json(endpoint + "/query", {"f": "json", "objectIds": ",".join(map(str, batch)), "outFields": "*", "returnGeometry": "true", "returnZ": "true", "returnM": "true", "returnTrueCurves": "true"}, path, post=True)
        actual = [int(f["attributes"][oid]) for f in data.get("features", [])]
        if set(actual) != set(batch) or len(actual) != len(batch) or data.get("exceededTransferLimit"):
            raise ValueError(f"Protected native batch count/IDs/transfer limit mismatch: {path}")
        return {"start": start, "path": rel(path), "sha256": digest(path), "feature_count": len(batch)}
    pages = []
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(page, start) for start in range(0, count, size)]
        for future in as_completed(futures):
            pages.append(future.result())
            if len(pages) % 20 == 0 or len(pages) == len(futures):
                print(f"Protected native pages {len(pages)}/{len(futures)}", flush=True)
    pages.sort(key=lambda r: r.pop("start"))
    destination = folder / "protected_ontario.gpkg"
    validation_path = folder / "validation.json"
    if destination.exists():
        prior = json.loads(validation_path.read_text())
        if digest(destination) != prior["sha256"]:
            raise ValueError("Existing protected native GPKG hash changed; retained")
    else:
        temporary = folder / "protected_ontario.building.gpkg"
        if temporary.exists():
            raise ValueError("Interrupted protected GPKG preparation retained; inspect before resuming")
        for i, record in enumerate(pages):
            frame = gpd.read_file(PROJECT / record["path"], engine="pyogrio")
            if len(frame) != record["feature_count"]:
                raise ValueError("GDAL native JSON feature count changed")
            pyogrio.write_dataframe(frame, temporary, layer="protected", driver="GPKG", append=i > 0)
        temporary.replace(destination)
    info = pyogrio.read_info(destination, layer="protected")
    if info["features"] != count:
        raise ValueError("Protected combined native data count mismatch")
    record = {"status": "ok", "title": definition["title"], "format": "GPKG", "data_path": rel(destination),
              "layer": "protected", "sha256": digest(destination), "bytes": destination.stat().st_size,
              "feature_count": count, "crs": info["crs"], "fields": list(info["fields"]), "pages": pages,
              "source_url": definition["source_url"], "endpoint": endpoint, "selection": {"where": where},
              "license": definition["license"], "publisher": definition["publisher"], "retrieved_utc": now(),
              "scope": "All Ontario LOC=9 source records; original full native-CRS responses retained",
              "coverage": {"province_wide_source_acquired": True, "real_world_completeness": "not_implied"},
              "metadata": rel(folder / "service_metadata.json"),
              "geometry_processing": "Exact native Esri JSON retained; GPKG conversion for analysis in the source CRS, without simplification, rounding, clipping, projection or validity repair",
              "limitations": definition["limitations"]}
    write_json(validation_path, record)
    print(f"READY protected: {count:,} features, {rel(destination)}", flush=True)
    return record


def audit_sources():
    """Offline integrity audit; never modifies a retained source payload."""
    manifest = json.loads(MANIFEST.read_text())
    audit = {"checked_utc": now(), "manifest": rel(MANIFEST), "manifest_sha256": digest(MANIFEST),
             "status": "ok", "layers": {}, "receipts_checked": 0, "native_files_checked": 0,
             "archives_checked": 0, "protected_pages_checked": 0, "errors": []}
    def check(path, expected):
        if not path.is_file() or digest(path) != expected:
            audit["errors"].append(f"Missing or mismatched retained source: {rel(path)}")
    for receipt_path in sorted(RAW.rglob("*.request.json")):
        receipt = json.loads(receipt_path.read_text())
        check(Path(str(receipt_path)[:-len(".request.json")]), receipt["sha256"])
        audit["receipts_checked"] += 1
    for key, row in manifest["layers"].items():
        if row.get("status") != "ok":
            audit["errors"].append(f"Unavailable source: {key}")
            continue
        if row.get("archive"):
            check(PROJECT / row["archive"], row["archive_sha256"])
            files_path = PROJECT / row["native_files_manifest"]
            check(files_path, row["native_files_manifest_sha256"])
            files = json.loads(files_path.read_text())
            for item in files["files"]:
                check(PROJECT / item["path"], item["sha256"])
                audit["native_files_checked"] += 1
            audit["archives_checked"] += 1
        else:
            check(PROJECT / row["data_path"], row["sha256"])
            for page in row.get("pages", []):
                check(PROJECT / page["path"], page["sha256"])
                audit["protected_pages_checked"] += 1
        info = pyogrio.read_info(PROJECT / row["data_path"], layer=row["layer"])
        if info["features"] != row["feature_count"]:
            audit["errors"].append(f"Native source feature count mismatch: {key}")
        audit["layers"][key] = {"feature_count": int(info["features"]), "crs": info["crs"],
                                  "data_path": row["data_path"], "layer": row["layer"]}
    audit["status"] = "failed" if audit["errors"] else "ok"
    audit["raw_cache_bytes"] = sum(p.stat().st_size for p in RAW.rglob("*") if p.is_file() and p.name != "integrity_audit.json")
    write_json(RAW / "integrity_audit.json", audit)
    print(json.dumps(audit, indent=2))
    if audit["errors"]:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layers", nargs="+", choices=list(DEFINITIONS), default=list(DEFINITIONS))
    parser.add_argument("--no-manifest", action="store_true", help="Acquire isolated sources and validation records without concurrent manifest writes")
    parser.add_argument("--audit", action="store_true", help="Verify local source hashes, receipts and feature counts without network access")
    args = parser.parse_args()
    if args.audit:
        audit_sources()
        return
    RAW.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {"schema_version": 1, "snapshot_date": "2026-11-25", "public_sources_only": True, "layers": {}, "historical_sources_unchanged": True}
    manifest["disk_before"] = {"checked_utc": now(), "free_bytes": shutil.disk_usage(RAW).free}
    if not args.no_manifest:
        write_json(MANIFEST, manifest)
    # Water and protected begin together; other archives queue in declared order.
    def task(key):
        return protected_layer(DEFINITIONS[key]) if key == "protected" else native_archive_layer(key, DEFINITIONS[key])
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = {executor.submit(task, key): key for key in args.layers}
        for future in as_completed(futures):
            key = futures[future]
            try:
                manifest["layers"][key] = future.result()
            except Exception as error:
                manifest["layers"][key] = {"status": "unavailable", "error": str(error), "source_url": DEFINITIONS[key]["source_url"], "raw_attempts_preserved": True}
                print(f"FAILED {key}: {error}", flush=True)
            manifest["updated_utc"] = now()
            if not args.no_manifest:
                write_json(MANIFEST, manifest)
    print("Source validation records saved" if args.no_manifest else f"Manifest saved: {rel(MANIFEST)}", flush=True)
    if any(manifest["layers"][key].get("status") != "ok" for key in args.layers):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
