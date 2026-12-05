"""Run the current provincial land screen offline and update its map layers."""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, DATA, check_map_unchanged, owned, read_json, relative, sha256, utc_now, write_json


def protect_current_map():
    original = read_json(DATA / "manifests/existing_map_baseline.json")
    pointer_path = DATA / "config/current_siting_run.json"
    pointer = read_json(pointer_path)
    names = set(original) | {"src/siting_results.js", relative(pointer_path), pointer["map_bundle"]}
    record = {"recorded_utc": utc_now(), "reason": "User-authorized provincial siting result integration",
              "original_baseline_preserved": "data/screening/manifests/existing_map_baseline.json",
              "run_id": pointer["run_id"], "files": {name: sha256(owned(name)) for name in sorted(names)}}
    write_json(DATA / "manifests/active_map_baseline.json", record)
    return record


def publish(output, *, verify_prior=True):
    """Attach an already-computed verified bundle; do not recompute source data."""
    output = owned(output)
    if verify_prior and (DATA / "manifests/active_map_baseline.json").exists():
        check_map_unchanged()
    run = read_json(output / "run.json")
    export = read_json(output / "display_export.json")
    if sha256(output / "run.json") != export["run_sha256"]:
        raise ValueError("The analysis run changed after display export")
    for name, digest in run["files"].items():
        if sha256(output / name) != digest:
            raise ValueError(f"Analysis output changed: {name}")
    for name, digest in export["files"].items():
        if sha256(output / name) != digest:
            raise ValueError(f"Display output changed: {name}")
    map_path = ROOT / "outputs/Ontario REZ Screening Map.html"
    previous = output / "previous_map.html"
    if map_path.exists() and not previous.exists():
        shutil.copy2(map_path, previous)
    pointer_path = DATA / "config/current_siting_run.json"
    prior_pointer = pointer_path.read_bytes() if pointer_path.exists() else None
    pointer = {"run_id": run["run_id"], "run": relative(output / "run.json"),
               "map_bundle": relative(output / "map_bundle.json"),
               "map_bundle_sha256": sha256(output / "map_bundle.json"),
               "report": relative(output / "Ontario Siting Results.html"),
               "scoring_enabled": False, "ranking_enabled": False,
               "coverage_status": run["coverage_status"]}
    write_json(pointer_path, pointer)
    try:
        subprocess.run([sys.executable, "-B", str(ROOT / "build_map.py")], cwd=ROOT, check=True)
    except BaseException:
        if prior_pointer is None:
            pointer_path.unlink(missing_ok=True)
        else:
            pointer_path.write_bytes(prior_pointer)
        raise
    baseline = protect_current_map()
    write_json(output / "map_integration.json", {
        "integrated_utc": utc_now(), "run_id": run["run_id"],
        "map": relative(map_path), "map_sha256": sha256(map_path),
        "previous_map": relative(previous), "previous_map_sha256": sha256(previous),
        "protection_baseline": "data/screening/manifests/active_map_baseline.json",
        "protected_files": len(baseline["files"]),
        "public_sources_only": True, "browser_render_verified": False})
    return map_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New output directory; completed runs are never overwritten")
    parser.add_argument("--publish-existing", type=Path, help="Publish a completed verified run")
    args = parser.parse_args()
    if args.publish_existing:
        print(publish(args.publish_existing))
        return
    check_map_unchanged()
    output = args.output or ROOT / "outputs/screening" / (
        datetime.now(ZoneInfo("America/Toronto")).strftime("%Y-%m-%d-ontario-siting-%H%M%S"))
    here = Path(__file__).resolve().parent
    regional = read_json(DATA / "config/siting_matrix.json").get("regional_screening", {}).get("enabled", False)
    scripts = ([
        ("additional_landcover.py", ["--prepare-only"]),
        ("regional_vector_masks.py", []),
        ("regional_run.py", ["--output", str(output)]),
    ] if regional else [
        ("provincial_grid.py", []), ("provincial_run.py", ["--output", str(output)]),
    ]) + [("provincial_export.py", ["--run", str(output)])]
    for script, arguments in scripts:
        subprocess.run([sys.executable, "-B", str(here / script), *arguments], cwd=ROOT, check=True)
    print(publish(output))


if __name__ == "__main__":
    main()
