"""Acquire public OpenStreetMap and StatCan settlement geometry for pilot studies.

Saves raw Overpass XML extracts and Ontario 2021 Statistics Canada population
centres under data/screening/raw/2026-11-28/osm/ with SHA-256 provenance.
Existing raw files and historical runs are never modified.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

import certifi


def build_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=certifi.where())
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
                ctx.load_verify_locations(cadata=res.stdout)
    return ctx


SSL_CTX = build_ssl_context()

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "data" / "screening" / "raw" / "2026-11-28" / "osm"
MANIFEST_PATH = ROOT / "data" / "screening" / "manifests" / "osm_pilots_2026-11-28.json"

OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

STATCAN_POP_ENDPOINT = (
    "https://geo.statcan.gc.ca/geo_wa/rest/services/2021/Digital_boundary_files/MapServer/7/query"
)

# Generous >3.5 km WGS84 halos fully enclosing each EPSG:26917 study window + 550 m buffers
STUDIES = {
    "huntsville": {
        "title": "Huntsville 100 km² study + >3.5 km halo",
        "bbox_wgs84": [-79.325, 45.250, -79.110, 45.405],  # west, south, east, north
        "study_bounds_26917": [634678.1519879013, 5015789.110317766, 644678.1519879013, 5025789.110317766],
    },
    "wellington_dufferin": {
        "title": "Wellington–Dufferin 3,960 km² study + >3.5 km halo",
        "bbox_wgs84": [-80.800, 43.665, -79.950, 44.335],  # west, south, east, north
        "study_bounds_26917": [520000.0, 4839000.0, 580000.0, 4905000.0],
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def overpass_query_for_bbox(west: float, south: float, east: float, north: float) -> str:
    b = f"{south},{west},{north},{east}"
    return f"""[out:xml][timeout:240];
(
  way["landuse"]({b});
  relation["landuse"]({b});
  way["leisure"]({b});
  relation["leisure"]({b});
  way["amenity"]({b});
  relation["amenity"]({b});
  way["aeroway"]({b});
  relation["aeroway"]({b});
  node["aeroway"]({b});
  way["railway"]({b});
  relation["railway"]({b});
  way["highway"]({b});
  way["building"]({b});
  relation["building"]({b});
  way["power"]({b});
  relation["power"]({b});
  node["power"]({b});
  way["man_made"]({b});
  relation["man_made"]({b});
  node["man_made"="wind_turbine"]({b});
  way["military"]({b});
  relation["military"]({b});
  way["tourism"]({b});
  relation["tourism"]({b});
  way["place"]({b});
  relation["place"]({b});
  way["natural"~"^(water|wetland|wood|scrub)$"]({b});
  relation["natural"~"^(water|wetland|wood|scrub)$"]({b});
  way["waterway"="riverbank"]({b});
  relation["waterway"="riverbank"]({b});
);
(._;>;);
out body;
"""


def fetch_overpass(query: str, dest: Path) -> dict:
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_err = None
    for endpoint in OVERPASS_ENDPOINTS:
        for attempt in range(1, 3):
            try:
                print(f"Requesting Overpass ({endpoint}, attempt {attempt}) -> {dest.name} ...", flush=True)
                req = urllib.request.Request(
                    endpoint,
                    data=payload,
                    headers={"User-Agent": "Ontario-REZ-Capstone-Screening/1.0 (Academic Research)"},
                )
                with urllib.request.urlopen(req, timeout=300, context=SSL_CTX) as resp:
                    data = resp.read()
                if b"</osm>" not in data[-512:]:
                    raise RuntimeError("Incomplete OSM XML response (missing closing </osm> tag)")
                if b"<remark>" in data and b"runtime error" in data.lower():
                    raise RuntimeError("Overpass returned runtime error remark inside XML")
                tmp = dest.with_suffix(".osm.part")
                tmp.write_bytes(data)
                tmp.replace(dest)
                return {
                    "endpoint": endpoint,
                    "retrieved_utc": utc_now(),
                    "bytes": dest.stat().st_size,
                    "sha256": sha256_file(dest),
                }
            except Exception as exc:
                last_err = exc
                print(f"  Overpass warning ({endpoint}): {exc}", flush=True)
                time.sleep(3 * attempt)
    raise RuntimeError(f"All Overpass endpoints failed for {dest.name}: {last_err}")


def fetch_statcan_population_centres(dest: Path) -> dict:
    print("Fetching Ontario 2021 Statistics Canada Population Centres ...", flush=True)
    # First obtain exact matching OBJECTIDs for Ontario (PRUID='35')
    id_params = urllib.parse.urlencode({
        "where": "PRUID='35'",
        "returnIdsOnly": "true",
        "f": "json",
    })
    req = urllib.request.Request(
        f"{STATCAN_POP_ENDPOINT}?{id_params}",
        headers={"User-Agent": "Ontario-REZ-Capstone-Screening/1.0"},
    )
    with urllib.request.urlopen(req, timeout=120, context=SSL_CTX) as resp:
        id_payload = json.loads(resp.read().decode("utf-8"))
    object_ids = sorted(id_payload.get("objectIds") or [])
    if not object_ids:
        raise RuntimeError("No Ontario population centre IDs returned from StatCan")

    features = []
    batch_size = 50
    for i in range(0, len(object_ids), batch_size):
        batch = object_ids[i : i + batch_size]
        q_params = urllib.parse.urlencode({
            "objectIds": ",".join(map(str, batch)),
            "outFields": "*",
            "outSR": "4326",
            "f": "geojson",
        })
        q_req = urllib.request.Request(
            f"{STATCAN_POP_ENDPOINT}",
            data=q_params.encode("utf-8"),
            headers={"User-Agent": "Ontario-REZ-Capstone-Screening/1.0"},
        )
        with urllib.request.urlopen(q_req, timeout=180, context=SSL_CTX) as resp:
            fc = json.loads(resp.read().decode("utf-8"))
        features.extend(fc.get("features") or [])

    if len(features) != len(object_ids):
        raise RuntimeError(f"Expected {len(object_ids)} population centres, got {len(features)}")

    out_fc = {"type": "FeatureCollection", "features": features}
    tmp = dest.with_suffix(".geojson.part")
    tmp.write_text(json.dumps(out_fc, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(dest)
    return {
        "endpoint": STATCAN_POP_ENDPOINT,
        "retrieved_utc": utc_now(),
        "feature_count": len(features),
        "bytes": dest.stat().st_size,
        "sha256": sha256_file(dest),
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict = {
        "schema_version": 1,
        "snapshot_date": "2026-11-28",
        "public_sources_only": True,
        "osm_license": "Open Database Licence (ODbL) 1.0 — © OpenStreetMap contributors",
        "osm_license_url": "https://www.openstreetmap.org/copyright",
        "statcan_license": "Statistics Canada Open Licence",
        "statcan_license_url": "https://www.statcan.gc.ca/en/reference/licence",
        "studies": {},
    }

    pop_dest = OUT_DIR / "statcan_population_centres_2021_ontario.geojson"
    if pop_dest.exists() and pop_dest.stat().st_size > 1000:
        fc = json.loads(pop_dest.read_text(encoding="utf-8"))
        pop_info = {
            "endpoint": STATCAN_POP_ENDPOINT,
            "reused_cached": True,
            "feature_count": len(fc.get("features") or []),
            "bytes": pop_dest.stat().st_size,
            "sha256": sha256_file(pop_dest),
        }
        print(f"Reusing cached {pop_dest.name} ({pop_info['feature_count']} features)", flush=True)
    else:
        pop_info = fetch_statcan_population_centres(pop_dest)
    manifest["statcan_population_centres_2021"] = {
        "path": str(pop_dest.relative_to(ROOT)),
        **pop_info,
    }

    for study_id, spec in STUDIES.items():
        osm_dest = OUT_DIR / f"{study_id}.osm"
        query = overpass_query_for_bbox(*spec["bbox_wgs84"])
        query_file = OUT_DIR / f"{study_id}.overpass.ql"
        query_file.write_text(query, encoding="utf-8")
        if osm_dest.exists() and osm_dest.stat().st_size > 1000:
            tail = osm_dest.read_bytes()[-512:]
            if b"</osm>" in tail:
                info = {
                    "reused_cached": True,
                    "bytes": osm_dest.stat().st_size,
                    "sha256": sha256_file(osm_dest),
                }
                print(f"Reusing cached {osm_dest.name} ({info['bytes']:,} bytes)", flush=True)
            else:
                info = fetch_overpass(query, osm_dest)
        else:
            info = fetch_overpass(query, osm_dest)

        manifest["studies"][study_id] = {
            "title": spec["title"],
            "bbox_wgs84": spec["bbox_wgs84"],
            "study_bounds_26917": spec["study_bounds_26917"],
            "osm_xml": str(osm_dest.relative_to(ROOT)),
            "query_file": str(query_file.relative_to(ROOT)),
            "query_sha256": sha256_file(query_file),
            **info,
        }

    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Saved OSM + StatCan manifest:", MANIFEST_PATH.relative_to(ROOT), flush=True)


if __name__ == "__main__":
    main()
