"""Cache public CLUPA geometry and energy-policy evidence without changing a map.

Rows are publisher-reported land-use directions, not site approval or proof of
Crown ownership. Missing, conflicting, and modifying policies stay explicit.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
from urllib.parse import quote

from bs4 import BeautifulSoup

import provincial_sources as public
from download_rasters import download

PROJECT = Path(__file__).resolve().parents[2]
RAW = PROJECT / "data/screening/raw/2026-11-25/additional_crown"
MANIFEST = PROJECT / "data/screening/manifests/additional_crown.json"
SERVICE = "https://ws.lioservices.lrc.gov.on.ca/arcgis2/rest/services/LIO_OPEN_DATA/LIO_Open06/MapServer"
POWER = "Commercial Power Generation Development"
ENERGY_WHERE = ("PERMITTED_USE_TYPE_ENG LIKE '%Power%' OR "
                "PERMITTED_USE_TYPE_ENG LIKE '%Energy%' OR "
                "PERMITTED_USE_TYPE_ENG LIKE '%Solar%' OR "
                "PERMITTED_USE_TYPE_ENG LIKE '%Wind%'")
SOURCE = "https://www.ontario.ca/page/crown-land-use-policy-atlas"
LIMITATIONS = [
    "Atlas policy polygons are illustrative planning boundaries, not cadastral proof of Crown ownership. Private, federal and Indigenous lands may occur within policy areas.",
    "Yes means the activity may be considered subject to guidelines, applicable legislation, licences, tenure, consultation and site-specific approvals; it is never project approval.",
    "No is a recorded commercial-power policy direction for the applicable Crown policy area, not an independently verified present-day legal opinion on every property within a polygon.",
    "No row, missing report, conflicting rows, and absent geometry remain unknown; omission never means permitted.",
    "Park reports commonly defer to separate approved management plans. Modifying policies and spatial overlays may add or change primary policy direction.",
    "The table has a general commercial-power activity rather than separate wind and solar permissions. Hydro-only guidelines or technology-specific restrictions require review.",
    "Public policy records warn that later legislation and management plans may supersede table content. Retrieval date does not replace policy update dates.",
    "Complete source retrieval does not establish full Ontario legal/policy coverage, Far North plan coverage, ownership or survey completeness.",
]


def asset(path):
    return {"path": public.rel(path), "sha256": public.digest(path), "bytes": path.stat().st_size}


def fetch_geometry(name, number, title, workers):
    """Reuse intact large pages and request missing complex geometry in small batches."""
    endpoint, folder = SERVICE + f"/{number}", RAW / name
    validation = folder / "validation.json"
    if validation.exists():
        prior = json.loads(validation.read_text())
        if public.digest(PROJECT / prior["geojson"]) != prior["sha256"]:
            raise ValueError("Retained geometry fails its prior verification")
        for page in prior["pages"]:
            if public.digest(PROJECT / page["path"]) != page["sha256"]:
                raise ValueError("Retained raw geometry page fails verification")
        print(f"{name}: retained complete source verified", flush=True)
        return prior
    meta = public.request_json(endpoint, {"f": "json"}, folder / "metadata.json")
    query = {"f": "json", "where": "1=1"}
    count = public.request_json(endpoint + "/query", {**query, "returnCountOnly": "true"}, folder / "count.json")["count"]
    ids = sorted(public.request_json(endpoint + "/query", {**query, "returnIdsOnly": "true"}, folder / "object_ids.json")["objectIds"])
    if count != len(ids) or count != len(set(ids)):
        raise ValueError("Geometry source count mismatch")
    oid = next(f["name"] for f in meta["fields"] if f["type"] == "esriFieldTypeOID")
    batches = []
    for offset in range(0, count, 100):
        batch = ids[offset:offset + 100]
        existing = folder / "pages" / f"{batch[0]}-{batch[-1]}-{len(batch)}.geojson"
        if existing.exists():
            batches.append(batch)
        else:
            batches.extend(batch[i:i + 25] for i in range(0, len(batch), 25))
    def page_task(batch):
        path = folder / "pages" / f"{batch[0]}-{batch[-1]}-{len(batch)}.geojson"
        result = public.request_json(endpoint + "/query", {
            "f": "geojson", "objectIds": ",".join(map(str, batch)), "outFields": "*",
            "returnGeometry": "true", "outSR": 4326, "returnZ": "true", "returnM": "false"}, path, post=True)
        features = result.get("features", [])
        public.validate_ids(features, batch, oid)
        if result.get("exceededTransferLimit") or result.get("properties", {}).get("exceededTransferLimit"):
            raise ValueError("Geometry transfer limit")
        return {**asset(path), "features": len(features), "first_id": batch[0], **public.summarise(features)}
    pages = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for future in as_completed([pool.submit(page_task, b) for b in batches]):
            pages.append(future.result())
            if len(pages) % 5 == 0 or len(pages) == len(batches):
                print(f"{name}: {len(pages)}/{len(batches)} verified pages", flush=True)
    pages.sort(key=lambda row: row["first_id"])
    combined = folder / f"{name}.geojson"
    part = combined.with_suffix(".geojson.part")
    with part.open("w") as stream:
        stream.write('{"type":"FeatureCollection","features":[')
        comma = False
        for page in pages:
            for f in json.loads((PROJECT / page["path"]).read_bytes())["features"]:
                if comma:
                    stream.write(",")
                stream.write(json.dumps(f, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
                comma = True
        stream.write("]}\n")
    if combined.exists() and public.digest(combined) != public.digest(part):
        raise ValueError("Existing source geometry differs; retained for review")
    part.replace(combined)
    record = {"status": "ok", "title": title, "geojson": public.rel(combined),
              "sha256": public.digest(combined), "bytes": combined.stat().st_size,
              "feature_count": count, "source_url": SOURCE, "endpoint": endpoint,
              "publisher": "Ontario Ministry of Natural Resources", "license": "Open Government Licence - Ontario",
              "license_url": "https://www.ontario.ca/page/open-government-licence-ontario",
              "retrieved_utc": json.loads((folder / "metadata.json.request.json").read_text())["retrieved_utc"],
              "scope": "Complete publisher Ontario source layer", "query_bbox": None,
              "coverage": {"province_wide_query_complete": True, "survey_completeness": "not_established_by_download"},
              "pages": pages, "metadata": public.rel(folder / "metadata.json"),
              "geometry_processing": "Full source attributes and vertices, publisher reprojection to EPSG:4326; no simplification, clipping, repair or rounding",
              "limitations": LIMITATIONS}
    for key in ["null_geometry_count", "empty_geometry_count", "invalid_geometry_count"]:
        record[key] = sum(page[key] for page in pages)
    public.write_json(folder / "validation.json", record)
    return record


def fetch_table(name, number, where="1=1"):
    """Verify exact published IDs and retain original JSON pages with receipts."""
    endpoint = SERVICE + f"/{number}"
    folder = RAW / name
    meta = public.request_json(endpoint, {"f": "json"}, folder / "metadata.json")
    oid = next(f["name"] for f in meta["fields"] if f["type"] == "esriFieldTypeOID")
    query = {"f": "json", "where": where}
    count = public.request_json(endpoint + "/query", {**query, "returnCountOnly": "true"}, folder / "count.json")["count"]
    ids = sorted(public.request_json(endpoint + "/query", {**query, "returnIdsOnly": "true"}, folder / "object_ids.json")["objectIds"])
    if count != len(ids) or count != len(set(ids)):
        raise ValueError(f"{name}: source count/ID mismatch")
    records, pages = [], []
    probe = RAW / {"policy_table": "policy_table_probe.json", "energy_use_table": "energy_use_probe.json"}[name]
    if probe.exists():
        receipt = json.loads(probe.with_suffix(".json.request.json").read_text())
        if public.digest(probe) != receipt["sha256"] or receipt["url"] != endpoint + "/query":
            raise ValueError("Retained source probe failed integrity/endpoint verification")
        result = json.loads(probe.read_bytes())
        records = [f["attributes"] for f in result.get("features", [])]
        got = [r[oid] for r in records]
        if set(got) != set(ids) or len(got) != len(ids) or result.get("exceededTransferLimit"):
            raise ValueError("Original all-row table response is not complete")
        pages.append({**asset(probe), "record_count": len(records), "original_all_row_response_verified_against_exact_source_ids": True})
    for offset in ([] if records else range(0, len(ids), 500)):
        batch = ids[offset:offset + 500]
        path = folder / "pages" / f"{batch[0]}-{batch[-1]}-{len(batch)}.json"
        result = public.request_json(endpoint + "/query", {
            "f": "json", "objectIds": ",".join(map(str, batch)), "outFields": "*",
            "returnGeometry": "false"}, path, post=True)
        part = [f["attributes"] for f in result.get("features", [])]
        got = [r[oid] for r in part]
        if set(got) != set(batch) or len(got) != len(batch) or result.get("exceededTransferLimit"):
            raise ValueError(f"{name}: incomplete/duplicate source page")
        records.extend(part)
        pages.append({**asset(path), "record_count": len(part)})
    records.sort(key=lambda r: r[oid])
    combined = folder / f"{name}.json"
    public.write_json(combined, {"records": records})
    return records, {"status": "ok", **asset(combined), "source_url": endpoint,
                     "record_count": count, "where": where, "pages": pages,
                     "object_id_field": oid, "full_selection_verified": True,
                     "metadata": public.rel(folder / "metadata.json")}


def report_url(ident, kind="Primary"):
    return ("https://www.lioapplications.lrc.gov.on.ca/services/CLUPA/xmlReader.aspx?"
            f"policy_ident={quote(ident, safe='')}&type={kind.lower()}&xsl=web-{kind.lower()}.xsl")


def decision(rows):
    """Do not promote missing or ambiguous evidence into permission."""
    flags = {str(r.get("PERMITTED_FLG_ENG") or "").strip() for r in rows}
    if not rows:
        return "no_explicit_power_row"
    if len(rows) != 1 or len(flags) != 1:
        return "conflicting_or_duplicate_rows"
    return {"No": "reported_no", "Maybe": "reported_maybe",
            "Yes": "reported_yes_subject_to_approval"}.get(next(iter(flags)), "unrecognized_permission")


def parse_report(path):
    soup = BeautifulSoup(path.read_bytes(), "html.parser")
    rows = []
    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"], recursive=False)]
        if len(cells) == 3 and cells[0] == POWER:
            rows.append({"activity": cells[0], "permission": cells[1], "guidelines": cells[2]})
    text = soup.get_text(" ", strip=True)
    stamp = re.search(r"Date Policy Report Last Updated\s*:?\s*(.*?)(?:Description|Land Use Intent)", text)
    return {"power_rows": rows, "last_updated_text": stamp.group(1).strip() if stamp else None}


def build_index(policies, uses, geometries, overlays):
    by_pk = {p["OGF_ID"]: p for p in policies}
    if len(by_pk) != len(policies):
        raise ValueError("Duplicate primary key in public policy table")
    uses_by_pk, modified_by = defaultdict(list), defaultdict(list)
    for row in uses:
        if row["CLUPA_POLICY_ID"] not in by_pk:
            raise ValueError("Unjoined permitted-use row")
        uses_by_pk[row["CLUPA_POLICY_ID"]].append(row)
    for p in policies:
        if (p["PRIMARY_CLUPA_POLICY_ID"] is not None
                and p["PRIMARY_CLUPA_POLICY_ID"] in by_pk
                and by_pk[p["PRIMARY_CLUPA_POLICY_ID"]]["POLICY_TYPE_FLG"] == "Primary"):
            modified_by[p["PRIMARY_CLUPA_POLICY_ID"]].append(p["OGF_ID"])
    geometry_ids = Counter(f["properties"]["POLICY_IDENT"] for f in geometries)
    overlay_ids = Counter(f["properties"]["POLICY_IDENT"] for f in overlays)
    result = []
    for p in policies:
        pk = p["OGF_ID"]
        energy = uses_by_pk[pk]
        power = [r for r in energy if r["PERMITTED_USE_TYPE_ENG"] == POWER]
        result.append({
            "policy_ident": p["POLICY_IDENT"], "policy_id": pk,
            "policy_type": p["POLICY_TYPE_FLG"], "primary_policy_id": p["PRIMARY_CLUPA_POLICY_ID"],
            "modifying_policy_ids": sorted(modified_by[pk]),
            "modifying_parent_link_valid": (None if p["POLICY_TYPE_FLG"] != "Modifying" else
                p["PRIMARY_CLUPA_POLICY_ID"] in by_pk and
                by_pk[p["PRIMARY_CLUPA_POLICY_ID"]]["POLICY_TYPE_FLG"] == "Primary"),
            "overlay_ident_from_policy_suffix": (p["POLICY_IDENT"].split("/", 1)[1]
                if p["POLICY_TYPE_FLG"] == "Modifying" and "/" in p["POLICY_IDENT"] else None),
            "primary_geometry_count": geometry_ids[p["POLICY_IDENT"]],
            "overlay_geometry_count": overlay_ids[p["POLICY_IDENT"]],
            "disposition": decision(power), "commercial_power_rows": power,
            "other_energy_rows": [r for r in energy if r not in power],
            "report_url": report_url(p["POLICY_IDENT"], p["POLICY_TYPE_FLG"]),
            "date_policy_last_updated": p["DATE_POLICY_LAST_UPDATED"],
            "crown_atlas_refresh_date": p["CROWN_ATLAS_REFRESH_DATE"],
            "land_area_description": p["LAND_AREA_DESCR_ENG"],
            "land_use_intent": p["LAND_USE_INTENT_DESCR_ENG"],
            "permitted_uses_preface": p["PERMITTED_USES_PREFACE_ENG"],
            "permitted_uses_addendum": p["PERMITTED_USES_ADDENDUM_ENG"],
            "official_area_ha": p["OFFICIAL_AREA_HA"],
            "additional_source_url": p["URL_ENG"],
        })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    started = public.now()
    public.RAW = RAW
    geometry_records = {}
    for key, number, title in [("clupa_primary", 5, "CLUPA Provincial policy areas"),
                               ("clupa_overlay", 4, "CLUPA modifying policy overlays")]:
        geometry_records[key] = fetch_geometry(key, number, title, max(1, min(args.workers, 4)))
    policies, policy_record = fetch_table("policy_table", 8)
    uses, energy_record = fetch_table("energy_use_table", 13, ENERGY_WHERE)
    def properties_only(record):
        result = []
        for page in record["pages"]:
            payload = json.loads((PROJECT / page["path"]).read_bytes())
            result.extend({"properties": feature["properties"]} for feature in payload["features"])
            del payload
        return result
    geometries = properties_only(geometry_records["clupa_primary"])
    overlays = properties_only(geometry_records["clupa_overlay"])
    index = build_index(policies, uses, geometries, overlays)
    index_path = RAW / "derived" / "policy_screening.json"
    public.write_json(index_path, {"schema_version": 1, "created_utc": public.now(),
        "source_tables": [policy_record["path"], energy_record["path"]],
        "limitations": LIMITATIONS, "records": index})
    # Bounded independent checks against the human-facing official policy reports.
    checks = []
    for ident in ["G4200", "PW4202", "C4382", "P4428", "E2283a", "C1519", "E2260w"]:
        path = RAW / "reports" / f"{ident}.html"
        record = download(report_url(ident), path)
        parsed = parse_report(path)
        rows = [x for x in index if x["policy_ident"] == ident and x["policy_type"] == "Primary"]
        table_rows = [r for x in rows for r in x["commercial_power_rows"]]
        expected = sorted((r["PERMITTED_FLG_ENG"], " ".join((r["PERMITTED_USE_GUIDELINES_ENG"] or "").split())) for r in table_rows)
        actual = sorted((r["permission"], " ".join(r["guidelines"].split())) for r in parsed["power_rows"])
        checks.append({"policy_ident": ident, "report": record, **parsed,
                       "table_matches_report": expected == actual})
    if not all(c["table_matches_report"] for c in checks):
        raise ValueError("Human-facing policy report differs from public table; retain sources for review")
    primary = [r for r in index if r["policy_type"] == "Primary"]
    known_ids = {p["policy_ident"] for p in primary}
    stats = {
        "policy_records": len(index), "primary_policy_records": len(primary),
        "energy_rows": len(uses), "commercial_power_rows": sum(len(r["commercial_power_rows"]) for r in index),
        "primary_disposition_counts": dict(Counter(r["disposition"] for r in primary)),
        "mapped_primary_disposition_counts": dict(Counter(r["disposition"] for r in primary if r["primary_geometry_count"])),
        "geometry_identifiers_without_primary_policy": sorted({f["properties"]["POLICY_IDENT"] for f in geometries} - known_ids),
        "primary_with_modifying_policies": sum(bool(r["modifying_policy_ids"]) for r in primary),
        "invalid_modifying_parent_links": [r["policy_ident"] for r in index if r["modifying_parent_link_valid"] is False],
        "report_spot_checks": len(checks),
    }
    # Inventory every retained artifact, including the exploratory evidence.
    inventory = [asset(p) for p in sorted(RAW.rglob("*")) if p.is_file() and ".part" not in p.name]
    public.write_json(MANIFEST, {
        "schema_version": 1, "status": "ok", "started_utc": started, "completed_utc": public.now(),
        "publisher": "Ontario Ministry of Natural Resources", "source_url": SOURCE,
        "license": "Open Government Licence - Ontario",
        "license_url": "https://www.ontario.ca/page/open-government-licence-ontario",
        "layers": geometry_records, "tables": {"policy": policy_record, "energy_use": energy_record},
        "policy_screening": {**asset(index_path), "derived": True, "join": "geometry.POLICY_IDENT → policy.POLICY_IDENT; policy.OGF_ID → permitted_use.CLUPA_POLICY_ID"},
        "recommended_screening_use": {
            "crown_context": "All retrieved primary policy polygons; this is planning context, not ownership.",
            "crown_restrictive_review": "Primary reported_no or reported_maybe polygons, plus every retrieved overlay as unresolved localized policy review. No automatic legal exclusion from these polygons alone.",
            "restrictive_primary_dispositions": ["reported_no", "reported_maybe"],
            "unresolved_overlay_count": len(overlays),
            "overlay_reason": "No overlay has been fully resolved for present energy-policy applicability. Modifying policy identifiers use primary/overlay suffixes and retain primary foreign keys; no missing row is interpreted as permission.",
        },
        "statistics": stats, "report_checks": checks, "limitations": LIMITATIONS,
        "artifacts": inventory, "retained_bytes": sum(a["bytes"] for a in inventory),
        "code": asset(Path(__file__)),
    })
    print(json.dumps(stats, indent=2), flush=True)
    print(f"Manifest: {public.rel(MANIFEST)}", flush=True)


if __name__ == "__main__":
    main()
