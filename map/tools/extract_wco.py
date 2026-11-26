"""Extract factual entries from the September 2025 Wind Concerns Ontario PDF.

Usage: python extract_wco.py SOURCE.pdf OUTPUT.json [--lower LAYER14.json --upper LAYER13.json]
Requires pypdf. The optional boundary responses use Geospatial Ontario's public
MapServer query with outFields=MUNICIPAL_NAME,MUNICIPAL_NAME_SHORTFORM,MUNICIPAL_TYPE,MUNID
and returnGeometry=false. The JSON retains each printed entry, including duplicates.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from pypdf import PdfReader


SOURCE_URL = "https://www.windconcernsontario.ca/wp-content/uploads/2025/09/Unwilling-Hosts-September-2025.pdf"
INDEX_URL = "https://www.windconcernsontario.ca/2024/11/27/map-of-ontario-unwilling-host-communities-tracking-opposition-to-wind-turbines/"
BOUNDARY_BASE = "https://ws.lioservices.lrc.gov.on.ca/arcgis2/rest/services/LIO_OPEN_DATA/LIO_Open03/MapServer"
COLUMN_GAP = re.compile(r"[ \t]{3,}(?=\d{1,3}\.\s)")
SOURCE_ENTRY = re.compile(r"^(\d{1,3})\.\s+(.+)$")
COUNTY_SUFFIX = re.compile(r"^(County(?: of)?|United Counties of)$", re.IGNORECASE)
MUNICIPAL_SUFFIX = re.compile(r"^(City(?: of)?|Township(?: of)?|Twp|Town(?: of)?)$", re.IGNORECASE)
# Resolve abbreviated or ambiguous labels using their printed municipality form
# and county, against Geospatial Ontario's public stable municipality IDs.
# 129 is deliberately unjoined. The publisher's St. Clair Shores name does not
# match the Township of St. Clair's Ontario name.
ALIASES = {
    14: ("42041", "The Blue Mountains"),
    43: ("7003", "Edwardsburgh/Cardinal"),
    57: ("28005", "Haldimand County"),
    58: ("14019", "Township of Hamilton, Northumberland County"),
    82: ("57051", "Macdonald, Meredith and Aberdeen Additional"),
    90: ("47003", "McNab/Braeside"),
    99: ("2011", "The Nation Municipality"),
    102: ("28030", "Norfolk County"),
    114: ("15005", "Otonabee-South Monaghan"),
    115: ("37001", "Township of Pelee"),
    116: ("31000", "County of Perth"),
    118: ("15000", "County of Peterborough"),
    124: ("2000", "United Counties of Prescott and Russell"),
}


def normalized(name):
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", plain.lower().replace("&", " and "))


def printed_parts(label):
    if ";" in label:
        return tuple(part.strip() for part in label.split(";", 1))
    if label.startswith("Asphodel-Norwood. "):
        return tuple(label.split(". ", 1))
    if "," in label:
        return tuple(part.strip() for part in label.rsplit(",", 1))
    return label, ""


def read_entries(reader):
    entries = []
    for page_number, page in enumerate(reader.pages, 1):
        for line_number, line in enumerate(page.extract_text(extraction_mode="layout").splitlines(), 1):
            for column, piece in enumerate(COLUMN_GAP.split(line.strip()), 1):
                match = SOURCE_ENTRY.fullmatch(piece.strip())
                if not match:
                    continue
                printed = " ".join(match[2].split())
                name, context = printed_parts(printed)
                if COUNTY_SUFFIX.fullmatch(context):
                    kind = "county_label"
                elif MUNICIPAL_SUFFIX.fullmatch(context):
                    kind = "municipal_form"
                else:
                    kind = "municipal_name"
                entries.append(dict(
                    number=int(match[1]), page=page_number, line=line_number, column=column,
                    printed=printed, name=name, context=context, printed_kind=kind
                ))
    entries.sort(key=lambda entry: entry["number"])
    if [entry["number"] for entry in entries] != list(range(1, 160)):
        raise ValueError("Expected the September edition's 159 numbered rows exactly once.")
    return entries


def boundary_index(path):
    data = json.loads(path.read_text())
    names = {}
    for feature in data["features"]:
        item = feature["attributes"]
        rows = names.setdefault(normalized(item["MUNICIPAL_NAME_SHORTFORM"]), {})
        rows[item["MUNID"]] = item
    return names


def attach_locations(entries, lower, upper):
    all_by_id = {key: item for index in (lower, upper) for matches in index.values()
                 for key, item in matches.items()}
    for entry in entries:
        key = normalized(entry["name"])
        matches = dict(lower.get(key, {}))
        if entry["printed_kind"] == "county_label":
            matches.update(upper.get(key, {}))
        if alias := ALIASES.get(entry["number"]):
            munid, public_name = alias
            if munid not in all_by_id:
                raise ValueError(f"Public municipality ID {munid} missing for {public_name}")
            matches = {munid: all_by_id[munid]}
            entry["boundary_alias"] = public_name
        if len(matches) != 1:
            entry["official_boundary_match"] = None
            entry["match_status"] = "no exact match" if not matches else "ambiguous"
            continue
        city = next(iter(matches.values()))
        if city["MUNICIPAL_TYPE"] not in {
            "Lower Tier Municipality", "Single Tier Municipality", "Upper Tier Municipality"
        }:
            raise ValueError(city)
        entry["official_boundary_match"] = dict(
            id=city["MUNID"], name=city["MUNICIPAL_NAME"], tier=city["MUNICIPAL_TYPE"]
        )
        entry["match_status"] = "matched"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--lower", type=Path)
    parser.add_argument("--upper", type=Path)
    args = parser.parse_args()
    if bool(args.lower) != bool(args.upper):
        parser.error("Supply both public boundary query responses together.")
    data = args.source.read_bytes()
    reader = PdfReader(args.source)
    entries = read_entries(reader)
    if args.lower:
        attach_locations(entries, boundary_index(args.lower), boundary_index(args.upper))
    summary = dict(
        printed_rows=len(entries), distinct_printed_rows=len({row["printed"] for row in entries}),
        county_labels=sum(row["printed_kind"] == "county_label" for row in entries)
    )
    if args.lower:
        matches = [e["official_boundary_match"] for e in entries if e["official_boundary_match"]]
        summary.update(
            distinct_local_matches=len({m["id"] for m in matches if m["tier"] != "Upper Tier Municipality"}),
            distinct_upper_matches=len({m["id"] for m in matches if m["tier"] == "Upper Tier Municipality"}),
            unresolved_rows=sum(not e["official_boundary_match"] for e in entries),
        )
    result = dict(
        source=dict(
            title="Municipalities Which Have Adopted Unwilling Host Resolutions",
            publisher="Wind Concerns Ontario",
            url=SOURCE_URL, related_publisher_context=INDEX_URL, publication_month="2025-09",
            pdf_creation_date=str(reader.metadata.creation_date), sha256=hashlib.sha256(data).hexdigest(),
            scope="Industrial wind power. Historical compilation of listed municipalities.",
            lower_boundary=BOUNDARY_BASE + "/14", upper_boundary=BOUNDARY_BASE + "/13"
        ),
        summary=summary,
        entries=entries
    )
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
