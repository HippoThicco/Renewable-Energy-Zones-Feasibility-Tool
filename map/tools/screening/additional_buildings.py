#!/usr/bin/env python3
"""Acquire and inspect the three official Ontario ODB v3 packages unchanged.

Public downloads only. No map/config mutation, geometry conversion or fabricated
coverage polygon. All source variables and provider/licence files are retained.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import ZipFile

PROJECT = Path(__file__).resolve().parents[2]
RAW = PROJECT / "data/screening/raw/2026-11-25/additional_buildings/statcan_odb_v3"
MANIFEST = PROJECT / "data/screening/manifests/additional_buildings.json"
PAGE = "https://www150.statcan.gc.ca/n1/pub/34-26-0001/342600012018001-eng.htm"
METADATA = "https://www150.statcan.gc.ca/n1/pub/34-26-0001/2018001/metadata-eng.htm"
BASE = "https://www150.statcan.gc.ca/pub/34-26-0001/2018001/zip/"
CHUNK = 8 * 1024 * 1024


def now():
    return datetime.now(timezone.utc).isoformat()


def relative(path):
    return str(path.relative_to(PROJECT))


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def download(url, path, prior=None):
    if path.exists() and prior and prior.get("sha256") == digest(path):
        return dict(prior, cached=True)
    errors = []
    partial = path.with_suffix(path.suffix + ".part")
    for attempt in range(1, 4):
        try:
            h = hashlib.sha256()
            count = 0
            req = Request(url, headers={"User-Agent": "Ontario-REZ-public-data-research/1.0"})
            with urlopen(req, timeout=90) as response, partial.open("wb") as f:
                length = response.headers.get("Content-Length")
                headers = {k: response.headers.get(k) for k in ("Content-Length", "Content-Type", "Last-Modified", "ETag")}
                final_url = response.geturl()
                while True:
                    block = response.read(CHUNK)
                    if not block:
                        break
                    f.write(block)
                    h.update(block)
                    count += len(block)
                if length and count != int(length):
                    raise IOError(f"Expected {length} bytes, received {count}")
            if count == 0:
                raise IOError("Empty download")
            partial.replace(path)
            return {"url": url, "final_url": final_url, "path": relative(path), "bytes": count,
                    "sha256": h.hexdigest(), "retrieved_at": now(), "http_headers": headers,
                    "attempts": attempt, "earlier_errors": errors, "cached": False}
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            errors.append({"attempt": attempt, "at": now(), "error": str(exc)})
            partial.unlink(missing_ok=True)
            if attempt < 3:
                time.sleep(attempt * 2)
    raise RuntimeError(json.dumps({"url": url, "errors": errors}))


def q(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def inspect_gpkg(path):
    result = {"path": relative(path), "bytes": path.stat().st_size,
              "sha256": digest(path), "layers": []}
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        # Read-only validation; no vacuum, journal changes or geometry rewrite.
        result["sqlite_quick_check"] = conn.execute("PRAGMA quick_check").fetchone()[0]
        rows = conn.execute("SELECT table_name, srs_id, min_x, min_y, max_x, max_y FROM gpkg_contents WHERE data_type='features'").fetchall()
        for name, srs_id, *extent in rows:
            columns = [{"name": r[1], "type": r[2]} for r in conn.execute(f"PRAGMA table_info({q(name)})")]
            available = {c["name"] for c in columns}
            geom = conn.execute("SELECT column_name, geometry_type_name FROM gpkg_geometry_columns WHERE table_name=?", (name,)).fetchone()
            item = {"name": name, "srs_id": srs_id, "extent_native": extent,
                    "geometry_column": geom[0], "geometry_type": geom[1], "columns": columns,
                    "feature_count": conn.execute(f"SELECT count(*) FROM {q(name)}").fetchone()[0]}
            for field in ("source", "type", "csdname", "prov_terr"):
                if field in available:
                    values = conn.execute(f"SELECT {q(field)},count(*) FROM {q(name)} GROUP BY {q(field)} ORDER BY count(*) DESC").fetchall()
                    item[field + "_value_counts"] = [{"value": v, "count": n} for v, n in values]
            attribute_counts = {}
            for field in ("type", "address", "height", "name", "units", "year_built"):
                if field in available:
                    nonnull, nonblank = conn.execute(f"SELECT count({q(field)}),sum(CASE WHEN trim(CAST({q(field)} AS TEXT)) <> '' THEN 1 ELSE 0 END) FROM {q(name)}").fetchone()
                    attribute_counts[field] = {"non_null": nonnull, "non_blank": nonblank or 0,
                                               "note": "Counts retain publisher sentinel values; not validated completeness or occupancy."}
            item["attribute_presence"] = attribute_counts
            result["layers"].append(item)
    finally:
        conn.close()
    return result


def acquire_part(part, prior):
    filename = f"ODB_v3_ON_{part}.zip"
    path = RAW / filename
    result = {"id": f"ontario_part_{part}", "status": "failed"}
    try:
        result["download"] = download(BASE + filename, path, prior.get("download"))
        dest = RAW / f"part_{part}"
        dest.mkdir(parents=True, exist_ok=True)
        members = []
        with ZipFile(path) as z:
            for info in z.infolist():
                pure = PurePosixPath(info.filename.replace("\\", "/"))
                if pure.is_absolute() or ".." in pure.parts:
                    raise ValueError(f"Unsafe archive path: {info.filename}")
                if info.is_dir():
                    continue
                target = dest.joinpath(*pure.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, target.open("wb") as out:
                    shutil.copyfileobj(src, out, length=CHUNK)
                if target.stat().st_size != info.file_size:
                    raise IOError(f"Extraction size mismatch: {info.filename}")
                members.append({"archive_member": info.filename, "path": relative(target),
                                "bytes": info.file_size, "crc32": f"{info.CRC:08x}"})
        result["members"] = members
        result["gpkg_files"] = [inspect_gpkg(dest.joinpath(*PurePosixPath(m["archive_member"]).parts))
                                for m in members if m["archive_member"].lower().endswith(".gpkg")]
        if not result["gpkg_files"]:
            raise ValueError("No GeoPackage in official package")
        result["feature_count"] = sum(layer["feature_count"] for gpkg in result["gpkg_files"] for layer in gpkg["layers"])
        result["status"] = "complete"
        print(f"Part {part}: {result['feature_count']:,} features validated", flush=True)
    except Exception as exc:
        result["error"] = str(exc)
        print(f"Part {part} failed: {exc}", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=3, choices=(1, 2, 3))
    args = parser.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    previous = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    oldparts = {p["id"]: p for p in previous.get("parts", [])}
    record = {
        "schema_version": 1, "dataset_id": "statcan_odb_v3_ontario", "status": "running",
        "started_at": now(), "publisher": "Statistics Canada", "title": "Open Database of Buildings, version3.0, Ontario parts1–3",
        "source_url": PAGE, "metadata_url": METADATA, "release_date": "2025-04-15",
        "licence": "Open Government Licence – Canada; bundled provider-specific provenance and licence records retained",
        "licence_url": "https://open.canada.ca/en/open-government-licence-canada",
        "scope": "All three Ontario packages supplied by publisher, native EPSG:3347 feature data",
        "coverage_claim": "Positive mapped-building evidence only; not complete Ontario buildings or statutory receptors",
        "source_collection_period": "2024-11/2025-04",
        "collection_date_is_observation_date": False,
        "limitations": ["Publisher describes incomplete coverage, primarily larger cities.",
                       "Provider download dates do not establish feature observation dates.",
                       "Source type/use/address/height may be absent, sentinel-coded or unverified.",
                       "Footprints do not establish occupancy, participation, permits or vacant-lot receptors.",
                       "No current all-Ontario noise-receptor clearance is inferred.",
                       "Overlap with previously acquired Ontario building sources requires provenance-aware use; do not sum as unique real-world buildings."],
        "source_documents": [], "parts": []}
    MANIFEST.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    olddocs = {d["url"]: d for d in previous.get("source_documents", []) if "url" in d}
    for url, filename in ((PAGE, "official_dataset_page.html"), (METADATA, "official_metadata.html")):
        try:
            record["source_documents"].append(download(url, RAW / filename, olddocs.get(url)))
        except Exception as exc:
            record["source_documents"].append({"url": url, "error": str(exc), "at": now()})
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(acquire_part, i, oldparts.get(f"ontario_part_{i}", {})) for i in (1, 2, 3)]
        for future in as_completed(futures):
            record["parts"].append(future.result())
            record["parts"].sort(key=lambda p: p["id"])
            MANIFEST.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    record["completed_at"] = now()
    record["feature_count"] = sum(p.get("feature_count", 0) for p in record["parts"])
    record["status"] = "complete" if len(record["parts"]) == 3 and all(p["status"] == "complete" for p in record["parts"]) else "partial_failure"
    MANIFEST.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"manifest": relative(MANIFEST), "status": record["status"], "feature_count": record["feature_count"]}), flush=True)
    return 0 if record["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
