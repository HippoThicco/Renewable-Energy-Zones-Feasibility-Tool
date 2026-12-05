"""Evaluate the public regional inventories without scoring or approval claims."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from pathlib import Path
import shutil
import sys

import numpy as np
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, DATA, owned, read_json, relative, sha256, utc_now, write_json
from provincial_run import COLORS, LABELS, PREPARED
from regional_rules import classify_regional, decode_regional_reasons, REGIONAL_CHECKS

DEFAULT_RUN = ROOT / "outputs/screening/2026-11-25-ontario-siting-02"
LOCAL_OLD = {"specialty_crops": "specialty_crops", "streams": "streams", "ansi": "ansi",
             "natural_heritage": "natural_heritage", "crown": "crown", "reserve": "reserve",
             "clean_generation": "clean_generation", "wind_turbines": "wind_turbines",
             "hydro_lines": "property_row_review", "hydro_sites": "property_row_review"}
LOCAL_NEW = {"wetlands": "wetlands", "protected": "protected", "agriculture_historic": "agricultural_land_base"}
MANDATORY_NEW = {"water", "wetlands", "protected", "roads", "building_review550",
                 "airports_wind_review6000", "agriculture_historic", "odb_buildings"}
MANDATORY_OLD = {"built_up", "buildings", "municipal", "airports", "specialty_crops", "ansi",
                 "hydro_lines", "hydro_sites", "clean_generation", "wind_turbines", "reserve"}


def require_regional_inventory(old, regional):
    """Do not assert a coverage gate for a named-but-failed inventory."""
    for label, manifest, required in (("existing", old, MANDATORY_OLD), ("regional", regional, MANDATORY_NEW)):
        for name in required:
            record = manifest.get("layers", {}).get(name, {})
            digest = record.get("sha256", "")
            if (record.get("status") != "ok" or not record.get("path")
                    or not isinstance(digest, str) or len(digest) != 64
                    or not isinstance(record.get("touched_cells"), int) or record["touched_cells"] <= 0):
                raise ValueError(f"Required {label} prepared inventory is not admitted: {name}")


def assemble_masks(fractions, flags, old, new, edge, technology, settings):
    """Pure window assembly; occupied dense footprints veto any partial cell.

    A coarse road/water/urban cell is conservatively omitted from regional
    candidates. This is explicitly different from asserting every square metre
    is occupied. One isolated building still triggers local footprint review.
    """
    shape = edge.shape
    empty = np.zeros(shape, bool)
    def band(values, key, index=0):
        return values[key][index] == 1 if key in values else empty
    occupied = band(old, "buildings", 1) | band(new, "odb_buildings", 1)
    greenhouse_full = np.nan_to_num(fractions[10]) >= 1 - 1e-6
    urban = band(old, "built_up") | (np.nan_to_num(fractions[9]) >= settings["urban_dominance_fraction"])
    partial = (band(old, "buildings") | band(new, "odb_buildings") | (flags[7] == 1)) & ~occupied & ~greenhouse_full
    masks = {
        "water": (flags[0] == 1) | band(new, "water"),
        "built_up": urban, "occupied_buildings": occupied | greenhouse_full,
        "physical_partial": partial, "mapped_urban_partial": (flags[6] == 1) & ~urban,
        "mapped_road_cell": band(new, "roads"), "boundary_edge": edge,
        "crop_wetland": flags[2] == 1, "crop_woodland": flags[3] == 1,
        "agricultural_cover_context": flags[5] == 1,
        "wco_direct_listing": band(old, "municipal"),
        "receptor_review": band(new, "building_review550") if technology == "wind" else empty,
        "airports": band(new, "airports_wind_review6000") if technology == "wind" else band(old, "airports"),
    }
    for source, reason in LOCAL_OLD.items():
        masks[reason] = masks.get(reason, empty) | band(old, source)
    for source, reason in LOCAL_NEW.items():
        masks[reason] = masks.get(reason, empty) | band(new, source)
    if "crown_context" in new:
        masks["crown"] = band(new, "crown_context")
    if "crown_restrictive_review" in new:
        masks["crown_policy_review"] = band(new, "crown_restrictive_review")
    return masks


def verify_record(record):
    if record.get("status") != "ok":
        raise ValueError("Unready prepared inventory")
    path = owned(record["path"])
    if sha256(path) != record["sha256"]:
        raise ValueError("Prepared inventory changed: " + record["path"])
    return path


def provenance_for(old, regional, landcover, spec):
    result = {}
    def append(reason, record):
        target = result.setdefault(reason, {"public": True, "source_urls": [], "inputs": []})
        for url in [record.get("source_url"), record.get("source_reference")]:
            if url and url not in target["source_urls"]:
                target["source_urls"].append(url)
        inputs = record.get("source_inputs") or [record]
        if isinstance(inputs, dict):
            inputs = list(inputs.values())
        for item in inputs:
            if not isinstance(item, dict):
                continue
            target["inputs"].append({k: item.get(k) for k in
                ("source_path", "data_path", "source_sha256", "scope", "retrieved_utc", "vintage", "limitations") if item.get(k) is not None})
            for url in [item.get("source_url"), item.get("source_reference")]:
                if url and url not in target["source_urls"]:
                    target["source_urls"].append(url)
        if record.get("limitations"):
            target["inputs"].append({"limitations": record["limitations"]})
    for name, record in old["layers"].items():
        if name in LOCAL_OLD:
            append(LOCAL_OLD[name], record)
        if name in {"built_up", "buildings", "airports"}:
            append({"built_up": "built_up", "buildings": "occupied_buildings", "airports": "airports"}[name], record)
    for name, record in regional["layers"].items():
        reason = {**LOCAL_NEW, "water": "water", "roads": "mapped_road_cell",
                  "building_review550": "receptor_review", "airports_wind_review6000": "airports",
                  "odb_buildings": "occupied_buildings", "crown_context": "crown",
                  "crown_restrictive_review": "crown_policy_review"}.get(name)
        if reason:
            append(reason, record)
    for reason in ("water", "built_up", "crop_wetland", "crop_woodland", "agricultural_cover_context", "mapped_urban_partial"):
        append(reason, landcover)
    adoption = spec["municipalities_policy"]["adopted_list_exclusion"]
    result["adopted_unwilling_municipality"] = {**adoption, "public": True,
        "note": "Entire directly listed municipality excluded under the user-adopted wind study policy. This is not a certification of current legal opposition."}
    return result


def run(output=DEFAULT_RUN):
    output = Path(output).resolve()
    if not output.is_relative_to((ROOT / "outputs/screening").resolve()):
        raise ValueError("Keep regional runs within this project")
    if (output / "run.json").exists():
        raise FileExistsError("Completed runs are preserved; choose another output directory")
    output.mkdir(parents=True, exist_ok=True)
    old = read_json(PREPARED / "vector_masks.json")
    regional = read_json(PREPARED / "regional_vectors.json")
    landcover = read_json(DATA / "manifests/additional_landcover.json")
    spec = read_json(DATA / "config/siting_matrix.json")
    settings = spec["regional_screening"]
    require_regional_inventory(old, regional)
    adoption = spec["municipalities_policy"]["adopted_list_exclusion"]
    if sha256(owned(adoption["source_path"])) != adoption["source_sha256"]:
        raise ValueError("The adopted municipal listing changed")
    if old["layers"]["municipal"]["listing_sha256"] != adoption["source_sha256"]:
        raise ValueError("The municipal join does not use the adopted source")
    provenance = provenance_for(old, regional, landcover, spec)
    write_json(output / "matrix_applied.json", spec)
    write_json(output / "regional_sources_applied.json", regional)
    write_json(output / "landcover_applied.json", landcover)
    source_catalogue = []
    manifests = ["provincial_sources.json", "additional_sources.json", "additional_buildings.json",
                 "additional_landcover.json", "additional_crown.json"]
    for name in manifests:
        path = DATA / "manifests" / name
        if not path.exists():
            continue
        content = read_json(path)
        records = content.get("layers", {name.removesuffix(".json"): content})
        for identifier, item in records.items():
            if not isinstance(item, dict):
                continue
            url = item.get("source_reference") or item.get("source_url") or item.get("source_page")
            if isinstance(url, str) and url.startswith("https://"):
                source_catalogue.append({"title": item.get("title") or identifier.replace("_", " ").title(),
                                         "url": url, "manifest": relative(path)})
    source_catalogue.append({"title": "Adopted September 2025 wind-host list", "url": adoption["source_url"]})
    code_snapshots = {}
    for name in ("common.py", "provincial_grid.py", "provincial_rules.py", "provincial_run.py",
                 "regional_rules.py", "regional_run.py", "regional_vector_masks.py",
                 "additional_landcover.py", "provincial_export.py"):
        source = ROOT / "tools/screening" / name
        copy = output / "code_snapshot" / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copy)
        code_snapshots[name] = {"path": relative(copy), "sha256": sha256(copy)}
    counts = {t: {str(s): 0 for s in LABELS} for t in ("wind", "solar")}
    profiles = {t: [{"status": 0, "reasons": []}] for t in counts}
    lookups = {t: {} for t in counts}
    catalogs, metadata = {}, {}
    source_checks = {key: True for key in REGIONAL_CHECKS if key != "land_cover"}
    input_files = {}
    with ExitStack() as stack:
        domain = stack.enter_context(rasterio.open(PREPARED / "ontario_mask.tif"))
        datasets = {}
        for key in ("merged_fractions", "merged_flags"):
            item = landcover["files"][key]
            path = owned(item["path"])
            if sha256(path) != item["sha256"]:
                raise ValueError("Land-cover evidence changed")
            datasets[key] = stack.enter_context(rasterio.open(path))
            input_files[relative(path)] = item["sha256"]
        old_datasets = {}
        for name, record in old["layers"].items():
            if name in set(LOCAL_OLD) | {"built_up", "buildings", "municipal", "airports"}:
                path = verify_record(record)
                old_datasets[name] = stack.enter_context(rasterio.open(path))
                input_files[relative(path)] = record["sha256"]
        new_datasets = {}
        for name, record in regional["layers"].items():
            if record.get("status") == "ok" and record.get("path"):
                path = verify_record(record)
                new_datasets[name] = stack.enter_context(rasterio.open(path))
                input_files[relative(path)] = record["sha256"]
        for name, dataset in [*datasets.items(), *old_datasets.items(), *new_datasets.items()]:
            if dataset.shape != domain.shape or dataset.transform != domain.transform or dataset.crs != domain.crs:
                raise ValueError("Misaligned prepared evidence: " + name)
        input_files[relative(PREPARED / "ontario_mask.tif")] = sha256(PREPARED / "ontario_mask.tif")
        profile = {**domain.profile, "count": 1, "compress": "deflate", "predictor": 1, "nodata": 0}
        writers = {t: {kind: stack.enter_context(rasterio.open(output / f"{t}_{kind}.tif", "w",
                    **{**profile, "dtype": dtype})) for kind, dtype in
                    (("status", "uint8"), ("reasons", "uint64"), ("profiles", "uint32"))} for t in counts}
        for number, (_, window) in enumerate(domain.block_windows(1)):
            inside = domain.read(1, window=window).astype(bool)
            if not inside.any():
                for values in writers.values():
                    for writer in values.values():
                        writer.write(np.zeros(inside.shape, writer.dtypes[0]), 1, window=window)
                continue
            edge = domain.read(3, window=window).astype(bool)
            fractions = datasets["merged_fractions"].read(window=window)
            flags = datasets["merged_flags"].read(window=window)
            old_values = {key: ds.read(window=window) for key, ds in old_datasets.items()}
            new_values = {key: ds.read(window=window) for key, ds in new_datasets.items()}
            for key, value in {**old_values, **new_values}.items():
                if not np.isin(value[:, inside], (0, 1)).all():
                    raise ValueError("Unclassified/non-boolean vector evidence inside the Ontario domain: " + key)
            cover = (flags[8] == 0) & (np.nan_to_num(fractions[1]) >= 1 - 1e-6) & ~edge
            for technology, outputs in writers.items():
                masks = assemble_masks(fractions, flags, old_values, new_values, edge, technology, settings)
                result = classify_regional(spec, technology, inside, masks,
                    coverage={**source_checks, "land_cover": cover}, provenance=provenance)
                status, reasons = result["status"], result["reasons"]
                catalogs[technology], metadata[technology] = result["reason_catalog"], result["metadata"]
                for code in LABELS:
                    counts[technology][str(code)] += int(np.count_nonzero(status == code))
                unique, inverse = np.unique(np.rec.fromarrays([status.ravel(), reasons.ravel()], names="status,reasons"), return_inverse=True)
                remap = np.zeros(len(unique), "uint32")
                for index, item in enumerate(unique):
                    code, bits = int(item["status"]), int(item["reasons"])
                    if not code:
                        continue
                    key = (code, bits)
                    if key not in lookups[technology]:
                        lookups[technology][key] = len(profiles[technology])
                        profiles[technology].append({"status": code, "reason_bits": str(bits),
                                                     "reasons": decode_regional_reasons(bits)})
                    remap[index] = lookups[technology][key]
                outputs["status"].write(status, 1, window=window)
                outputs["reasons"].write(reasons, 1, window=window)
                outputs["profiles"].write(remap[inverse].reshape(inside.shape), 1, window=window)
            if number % 100 == 0:
                print("Classified regional block", number, flush=True)
        for technology, values in writers.items():
            for kind, writer in values.items():
                writer.update_tags(matrix=spec["version"], technology=technology, assessment_level="regional_preliminary",
                    agricultural_profile="general_ontario", scoring_enabled="false", kind=kind,
                    interpretation="250 m regional candidate screen; no mapped conflict is not legal clearance")
    record = {"schema_version": 2, "run_id": output.name, "created_utc": utc_now(),
        "matrix_version": spec["version"], "matrix_sha256": sha256(output / "matrix_applied.json"),
        "assessment_level": "regional_preliminary", "agricultural_profile": "general_ontario",
        "scoring_enabled": False, "ranking_enabled": False, "public_sources_only": True,
        "coverage_status": "Regional inventories evaluated; source limits and site due diligence retained",
        "grid": read_json(PREPARED / "grid.json"), "status_labels": LABELS, "colors": COLORS,
        "cell_counts": counts, "profiles": profiles, "reason_catalog": catalogs,
        "classification_metadata": metadata, "regional_inventory_checks": source_checks,
        "vector_masks": old, "regional_vectors": regional, "landcover": landcover,
        "input_files": input_files,
        "source_catalogue": source_catalogue, "code_snapshots": code_snapshots,
        "area_note": "Cell counts include partial boundary cells and conservative footprint-intersecting cells; not parcel or usable-area totals.",
        "interpretation": [
            settings["green_meaning"],
            "Direct-listed unwilling municipalities are excluded in full for wind under the user's study policy. The wind list is not transferred to solar.",
            "Dense built-up footprints, actual mapped road-crossing cells and mapped water are excluded conservatively, even on partial cell overlaps.",
            "Isolated buildings and wind receptor/airport proxies trigger local review; the coarse cell is not a proposed turbine position or project boundary.",
            "Only missing regional evidence and mapped local review triggers produce amber; project approvals and unmapped site conditions remain explicit follow-up on green areas.",
            "Current agricultural designation and LT2 eligibility are not inferred from generic crop cover; mapped designated/candidate agricultural areas remain review triggers.",
            "No resource magnitude, road/grid proximity preference, cost, score or ranking decides these results.",
        ],
        "files": {name: sha256(output / name) for name in
            [f"{t}_{kind}.tif" for t in counts for kind in ("status", "reasons", "profiles")]}}
    write_json(output / "run.json", record)
    print(counts, flush=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_RUN)
    run(parser.parse_args().output)
