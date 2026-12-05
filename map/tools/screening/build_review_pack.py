"""Build a separate ten-location review interface without changing the map or pilot."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, check_map_unchanged, read_json, sha256, write_json


def build(output):
    output = output.resolve()
    data = read_json(output / "review_data.json")
    assert len(data["locations"]) == 10
    assert {t: sum(x["technology"] == t for x in data["locations"]) for t in ("wind", "solar")} == {"wind": 5, "solar": 5}
    run = ROOT / data["source_run"]["path"]
    assert sha256(run / "run.json") == data["source_run"]["sha256"]
    for location in data["locations"]:
        assert sha256(output / location["figure"]) == location["figure_sha256"]
    rules = read_json(run / "rules.json")
    data["pack_id"] = "2026-11-25-ten-location-review-v1"
    data["weights"] = {tech: rules["scenarios"][tech]["weights"] for tech in ("wind", "solar")}
    data["planning_sources"] = [
        {"title": "Wellington County official plan and land-use schedules", "url": "https://www.wellington.ca/business-development/planning-development/official-plan-land-use"},
        {"title": "Dufferin County consolidated official plan (2025)", "url": "https://www.dufferincounty.ca/wp-content/uploads/2025/09/DCOP-Consolidated_2025-1.pdf"},
        {"title": "Dufferin OPA3 approval decision", "url": "https://www.dufferincounty.ca/wp-content/uploads/2024/10/Notice-of-Decision-OPA-3.pdf"},
        {"title": "Dufferin mapping guidance and designation limitations", "url": "https://www.dufferincounty.ca/mapping/"},
    ]
    data["basemaps"] = [x for x in read_json(ROOT / "data/basemaps.json") if x["id"] in ("google_satellite", "voyager")]
    carto = read_json(ROOT / "assets/carto_basemaps.json").get("api_key", "")
    for basemap in data["basemaps"]:
        if basemap["id"] == "voyager" and carto:
            basemap["template"] += "?key=" + quote(carto, safe="")
    assets = output / "assets"
    assets.mkdir(exist_ok=True)
    for name in ("review-pack.css", "review-pack.js"):
        shutil.copyfile(ROOT / "assets/screening" / name, assets / name)
    shutil.copyfile(ROOT / "assets/screening/review-instructions.txt", output / "START HERE.txt")
    for name in ("leaflet.js", "leaflet.css", "leaflet-LICENSE.txt", "google-maps-logo.png"):
        shutil.copyfile(ROOT / "assets/vendor" / name, assets / name)
    shutil.copytree(ROOT / "assets/vendor/images", assets / "images", dirs_exist_ok=True)
    template = (ROOT / "assets/screening/review-pack.html").read_text()
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    (output / "Ten Location Review.html").write_text(template.replace("__REVIEW_DATA__", payload), encoding="utf-8")
    verification = {"map": check_map_unchanged(), "source_run_sha256": sha256(run / "run.json"),
                    "locations": [x["candidate_id"] for x in data["locations"]],
                    "note": "Review interface only. No candidate decisions or source changes are made by this build.",
                    "files": {str(p.relative_to(output)): sha256(p) for p in sorted(output.rglob("*")) if p.is_file() and p.name != "review_pack_build.json"}}
    write_json(output / "review_pack_build.json", verification)
    print("Review pack built:", output / "Ten Location Review.html")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/screening/2026-11-25-ten-location-review")
    build(parser.parse_args().output)
