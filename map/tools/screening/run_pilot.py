"""Run an offline, provisional wind/solar screening experiment on saved public data.

This does not alter the Folium viewer. Results are candidate search areas, not
engineering layouts, land permissions, procurement eligibility or grid capacity.
"""
from __future__ import annotations

import argparse
from collections import Counter
import copy
import csv
from datetime import datetime, timezone
import math
from importlib.metadata import version
from pathlib import Path
import sys

import geopandas as gpd
import numpy as np
from pyproj import Transformer
import rasterio
from rasterio.features import geometry_mask, rasterize, shapes
from rasterio.transform import rowcol, xy
from shapely import STRtree, points
from shapely.geometry import box, mapping, shape
from shapely.ops import transform as transform_geometry, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, ROOT, check_map_unchanged, owned, read_json, relative, sha256, utc_now, write_json

CORE_VECTORS = {"water", "streams", "wetlands", "protected", "roads", "buildings",
                "built_up", "airports", "agricultural_land_base", "specialty_crops", "municipal"}
FLAG_VECTORS = {"ansi", "natural_heritage", "crown", "reserve", "soil_cli", "clean_generation", "wind_turbines"}


def rising(value, minimum, maximum):
    if maximum <= minimum:
        raise ValueError("Score range must increase")
    return np.clip((value - minimum) / (maximum - minimum), 0, 1) * 100.0


def falling(value, best, maximum):
    return 100.0 - rising(value, best, maximum)


def combine_scores(components, weights):
    if set(components) != set(weights) or not math.isclose(sum(weights.values()), 1.0, abs_tol=1e-8):
        raise ValueError("Score weights must match components and sum to one")
    if any(weight < 0 for weight in weights.values()):
        raise ValueError("Negative weights are not supported")
    result = np.zeros_like(next(iter(components.values())), dtype="float32")
    for name, values in components.items():
        # Unknown criteria remain unknown, including in a zero-weight scenario.
        result += values * weights[name]
    return result


def vector_mask(geometries, grid, buffer_m=0.0):
    transform = rasterio.Affine(*grid["transform"])
    extent = box(*grid["bounds"])
    selected = []
    for geometry in geometries:
        if geometry is None or geometry.is_empty:
            continue
        candidate = geometry.buffer(buffer_m) if buffer_m else geometry
        if candidate.intersects(extent):
            selected.append(candidate)
    if not selected:
        return np.zeros((grid["height"], grid["width"]), dtype=bool)
    return rasterize([(g, 1) for g in selected], out_shape=(grid["height"], grid["width"]),
                     transform=transform, fill=0, all_touched=True, dtype="uint8").astype(bool)


def distances(geometries, grid, mask, max_distance):
    """Exact planar point-to-feature distance; halo prevents clipped edge bias."""
    output = np.full(mask.shape, np.nan, dtype="float32")
    rows, cols = np.where(mask)
    transform = rasterio.Affine(*grid["transform"])
    selected = [g for g in geometries if g is not None and not g.is_empty]
    if not selected:
        # Successfully retrieved empty coverage has no mapped feature nearby.
        output[mask] = max_distance
        return output
    tree = STRtree(selected)
    for start in range(0, len(rows), 40000):
        rr, cc = rows[start:start + 40000], cols[start:start + 40000]
        xx, yy = xy(transform, rr, cc)
        indices, values = tree.query_nearest(points(xx, yy), return_distance=True, all_matches=False,
                                             max_distance=max_distance)
        local = np.full(len(rr), max_distance, dtype="float32")
        local[indices[0]] = values
        output[rr, cc] = local
    return output


def separated_positions(rows, cols, scores, transform, spacing):
    """Greedy grid-sampled trial positions, never a turbine engineering layout."""
    order = np.lexsort((cols, rows, -scores))
    bins = {}
    chosen = []
    for index in order:
        x, y = xy(transform, int(rows[index]), int(cols[index]))
        key = (math.floor(x / spacing), math.floor(y / spacing))
        neighbours = [p for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                      for p in bins.get((key[0] + dx, key[1] + dy), [])]
        if any((x - p[0]) ** 2 + (y - p[1]) ** 2 < spacing ** 2 - 1e-6 for p in neighbours):
            continue
        bins.setdefault(key, []).append((x, y))
        chosen.append((int(rows[index]), int(cols[index]), float(x), float(y), float(scores[index])))
    return chosen


def mask_geometry(mask, transform):
    pieces = [shape(geometry) for geometry, value in shapes(mask.astype("uint8"), mask=mask,
                                                         transform=transform, connectivity=4) if value == 1]
    return unary_union(pieces) if pieces else None


class Pilot:
    def __init__(self, prepared, rules):
        self.prepared = prepared
        self.rules = rules
        self.grid = prepared["grid"]
        self.transform = rasterio.Affine(*self.grid["transform"])
        self.mask = geometry_mask([self.grid["region"]], out_shape=(self.grid["height"], self.grid["width"]),
                                  transform=self.transform, invert=True)
        self.vectors, self.rasters = {}, {}
        self.unavailable = []
        self.mask_cache = {}
        for layer, record in prepared["layers"].items():
            if record.get("status") != "ok":
                self.unavailable.append(layer)
                continue
            path = owned(record["path"])
            if sha256(path) != record["sha256"]:
                raise ValueError(f"Prepared input hash changed: {layer}")
            if path.suffix == ".gpkg":
                frame = gpd.read_file(path)
                if frame.crs != self.grid["crs"]:
                    raise ValueError(f"Prepared vector CRS differs: {layer}")
                self.vectors[layer] = frame
            else:
                with rasterio.open(path) as source:
                    if source.transform != self.transform or source.shape != self.mask.shape or source.crs != self.grid["crs"]:
                        raise ValueError(f"Prepared raster grid differs: {layer}")
                    self.rasters[layer] = source.read(1)
                for name, auxiliary in record.get("auxiliary", {}).items():
                    auxiliary_path = owned(auxiliary["path"])
                    if sha256(auxiliary_path) != auxiliary["sha256"]:
                        raise ValueError(f"Prepared auxiliary mask hash changed: {name}")
                    with rasterio.open(auxiliary_path) as source:
                        if source.transform != self.transform or source.shape != self.mask.shape or source.crs != self.grid["crs"]:
                            raise ValueError(f"Auxiliary mask grid differs: {name}")
                        self.rasters[name] = source.read(1)
        print("Loaded saved analysis data", flush=True)
        if "crop_cover" in self.rasters and not {"crop_physical_mask", "crop_unknown_mask"}.issubset(self.rasters):
            raise ValueError("Crop preparation lacks native physical/unknown masks; rerun prepare.py")
        self.distance = {}
        for layer in ["hydro_lines", "hydro_sites", "roads", "wind_turbines", "clean_generation"]:
            if layer in self.vectors:
                maximum = 30000 if layer.startswith("hydro_") else 10000
                self.distance[layer] = distances(self.vectors[layer].geometry, self.grid, self.mask, maximum)
                print("Measured distances:", layer, flush=True)
            else:
                self.distance[layer] = np.full(self.mask.shape, np.nan, dtype="float32")
        self.agriculture_masks = self.agriculture()

    def layer_mask(self, layer, buffer_m=0):
        key = (layer, buffer_m)
        if key not in self.mask_cache:
            frame = self.vectors.get(layer)
            self.mask_cache[key] = vector_mask(frame.geometry if frame is not None else [], self.grid, buffer_m)
        return self.mask_cache[key]

    def agriculture(self):
        output = {key: np.zeros_like(self.mask) for key in ["prime", "candidate", "specialty"]}
        frame = self.vectors.get("agricultural_land_base")
        if frame is not None:
            column = next((name for name in ["Identification", "LAND_TYPE", "IDENTIFICATION"] if name in frame), None)
            if column is None:
                raise ValueError("Agricultural designation field not identified")
            descriptions = frame[column].fillna("").str.lower()
            recognized = descriptions.str.contains("prime|candidate|specialty", regex=True)
            if not recognized.all():
                raise ValueError("Unrecognized agriculture categories; explicit review required")
            for key in output:
                output[key] = vector_mask(frame.loc[descriptions.str.contains(key)].geometry, self.grid)
        output["specialty"] |= self.layer_mask("specialty_crops")
        return output

    def evaluate(self, technology, settings=None, overrides=None):
        settings = copy.deepcopy(settings or self.rules["scenarios"][technology])
        overrides = overrides or {}
        raster = self.rasters.get("wind" if technology == "wind" else "solar", np.full(self.mask.shape, np.nan))
        slope = self.rasters.get("slope", np.full(self.mask.shape, np.nan))
        crop = self.rasters.get("crop_cover", np.full(self.mask.shape, np.nan))
        landcover = np.full(self.mask.shape, np.nan, dtype="float32")
        for value, score in settings["landcover_scores"].items():
            landcover[crop == int(value)] = score
        if "crop_unknown_mask" in self.rasters:
            landcover[self.rasters["crop_unknown_mask"] > 0] = np.nan
        grid_distance = np.minimum(self.distance["hydro_lines"], self.distance["hydro_sites"])
        components = {
            "resource": rising(raster, settings["resource"]["min"], settings["resource"]["max"]),
            "grid": falling(grid_distance, settings["grid_distance"]["best_m"], settings["grid_distance"]["max_m"]),
            "terrain": falling(slope, settings["slope"]["best_deg"], settings["slope"]["max_deg"]),
            "roads": falling(self.distance["roads"], settings["road_distance"]["best_m"], settings["road_distance"]["max_m"]),
            "landcover": landcover,
        }
        score = combine_scores(components, settings["weights"])
        exclusions = {}
        buffers = {**self.rules["exclusions"]["shared"], **self.rules["exclusions"][technology], **overrides}
        for layer in ["water", "streams", "wetlands", "protected", "roads", "buildings", "airports", "built_up"]:
            exclusions[layer] = self.layer_mask(layer, buffers.get(layer + "_buffer_m", 0))
        exclusions["specialty_crop_proxy"] = self.agriculture_masks["specialty"]
        if technology == "solar":
            exclusions["prime_agriculture_proxy"] = self.agriculture_masks["prime"]
        exclusions["classified_water_wetland_occupied_cover"] = (
            self.rasters["crop_physical_mask"] > 0 if "crop_physical_mask" in self.rasters else
            np.isin(crop, self.rules.get("landcover", {}).get("physical_exclusion_codes", [])))
        exclusions["slope_trial_limit"] = np.isfinite(slope) & (slope > settings["slope"]["max_deg"])
        excluded = np.logical_or.reduce(list(exclusions.values())) & self.mask
        missing_required = sorted(CORE_VECTORS - set(self.vectors))
        missing_required += [x for x in ["wind" if technology == "wind" else "solar", "slope", "crop_cover"] if x not in self.rasters]
        if "hydro_lines" not in self.vectors or "hydro_sites" not in self.vectors:
            missing_required.append("grid_geography")
        known = self.mask & np.isfinite(score)
        if missing_required:
            known[:] = False
        available = known & ~excluded
        selected = available & (score >= settings["score_threshold"])
        flags = {name: self.layer_mask(name) & self.mask for name in ["ansi", "natural_heritage", "crown", "reserve", "soil_cli"]}
        flags.update({"prime_agriculture_review": self.agriculture_masks["prime"] & self.mask,
                      "candidate_agriculture_review": self.agriculture_masks["candidate"] & self.mask,
                      "existing_turbines_nearby": self.distance["wind_turbines"] <= self.rules.get("flags", {}).get("existing_wind_turbine_review_distance_m", 500),
                      "existing_generation_nearby": self.distance["clean_generation"] <= self.rules.get("flags", {}).get("existing_generation_review_distance_m", 1000)})
        hectares = self.grid["cell_size_m"] ** 2 / 10000
        summary = {"technology": technology, "status": "provisional_only",
                   "score_threshold": settings["score_threshold"], "weights": settings["weights"],
                   "missing_required_datasets": missing_required,
                   "pilot_ha": float(self.mask.sum() * hectares),
                   "excluded_union_ha": float(excluded.sum() * hectares),
                   "unknown_not_excluded_ha": float((self.mask & ~excluded & ~known).sum() * hectares),
                   "available_under_trial_rules_ha": float(available.sum() * hectares),
                   "above_score_threshold_ha": float(selected.sum() * hectares),
                   "individual_exclusion_ha_overlaps_not_additive": {name: float((value & self.mask).sum() * hectares) for name, value in exclusions.items()},
                   "landcover_unmapped_classes": [int(value) for value in np.unique(crop[self.mask & np.isfinite(crop)]) if str(int(value)) not in settings["landcover_scores"]],
                   "global_review_requirements": self.rules.get("critical_gaps", []),
                   "grid_access_note": "Distance to public mapped infrastructure only. Voltage, connection suitability, headroom and deliverability remain unverified."}
        return {"settings": settings, "score": score, "components": components, "excluded": excluded,
                "known": known, "available": available, "selected": selected, "flags": flags,
                "exclusions": exclusions, "summary": summary}

    def candidates(self, technology, result):
        selected, score = result["selected"], result["score"]
        settings = result["settings"]
        candidates, positions = [], []
        hectare_per_cell = self.grid["cell_size_m"] ** 2 / 10000
        to_wgs84 = Transformer.from_crs(self.grid["crs"], 4326, always_xy=True).transform
        geometries = []
        if technology == "solar":
            for geometry, value in shapes(selected.astype("uint8"), mask=selected, transform=self.transform, connectivity=4):
                polygon = shape(geometry)
                if value == 1 and polygon.area / 10000 >= settings["min_patch_ha"]:
                    geometries.append((polygon, None))
        else:
            # Fixed 5 km windows group feasible positions even across unsuitable
            # gaps. The output geometry remains only qualifying cells, not a
            # filled-in project envelope. Windows are alternatives, not additive.
            size = settings.get("search_window_m", 5000)
            rows, cols = np.where(selected)
            xx, yy = xy(self.transform, rows, cols)
            tile_x, tile_y = np.floor(np.asarray(xx) / size).astype(int), np.floor(np.asarray(yy) / size).astype(int)
            codes = tile_x.astype("int64") * 100000 + tile_y
            for code in np.unique(codes):
                subset = codes == code
                rr, cc = rows[subset], cols[subset]
                if len(rr) * hectare_per_cell < settings["min_patch_ha"]:
                    continue
                trial = separated_positions(rr, cc, score[rr, cc], self.transform, settings["turbine_spacing_m"])
                if len(trial) < settings["min_turbine_positions"]:
                    continue
                local_mask = np.zeros_like(selected)
                local_mask[rr, cc] = True
                geometries.append((mask_geometry(local_mask, self.transform), trial))
        for geometry, trial_positions in geometries:
            geometry = geometry.intersection(shape(self.grid["region"]))
            if geometry.is_empty or geometry.area / 10000 < settings["min_patch_ha"]:
                continue
            sample_mask = geometry_mask([mapping(geometry)], transform=self.transform, out_shape=selected.shape, invert=True)
            sample_mask &= selected
            rr, cc = np.where(sample_mask)
            if not len(rr):
                continue
            best = np.argmax(score[rr, cc])
            px, py = xy(self.transform, int(rr[best]), int(cc[best]))
            lon, lat = to_wgs84(px, py)
            props = {"technology": technology, "status": "PROVISIONAL — further assessment required",
                     "mean_score": round(float(score[sample_mask].mean()), 2),
                     "minimum_score": round(float(score[sample_mask].min()), 2),
                     "qualifying_area_ha": round(float(geometry.area / 10000), 2),
                     "selected_cell_area_ha": round(float(sample_mask.sum() * hectare_per_cell), 2),
                     "representative_longitude": float(lon), "representative_latitude": float(lat),
                     "resource_mean": round(float(self.rasters["wind" if technology == "wind" else "solar"][sample_mask].mean()), 3),
                     "resource_units": settings["resource"]["units"],
                     "slope_mean_deg": round(float(self.rasters["slope"][sample_mask].mean()), 2),
                     "nearest_mapped_line_m": round(float(self.distance["hydro_lines"][sample_mask].min()), 1),
                     "nearest_mapped_station_m": round(float(self.distance["hydro_sites"][sample_mask].min()), 1),
                     "review_flags": [name for name, value in result["flags"].items() if np.any(value & sample_mask)],
                     "universal_flags": ["current_agricultural_designations_unverified", "receptor_completeness_unverified",
                                         "habitat_surveys_missing", "land_rights_and_engagement_unverified", "grid_capacity_unverified"],
                     "trial_turbine_positions": len(trial_positions) if trial_positions is not None else None,
                     "component_scores": {name: round(float(value[sample_mask].mean()), 2) for name, value in result["components"].items()},
                     "method": "contiguous_cells" if technology == "solar" else "5km_search_window_with_separated_trial_positions"}
            candidates.append({"geometry": geometry, "properties": props, "positions": trial_positions,
                               "sample_mask": sample_mask})
        candidates.sort(key=lambda item: (-item["properties"]["mean_score"], -item["properties"]["qualifying_area_ha"],
                                          item["properties"]["representative_longitude"]))
        features = []
        validation = []
        for index, candidate in enumerate(candidates, 1):
            props = candidate["properties"]
            props["candidate_id"] = f"{technology.upper()}-{index:03d}"
            props["rank"] = index
            features.append({"type": "Feature", "geometry": mapping(transform_geometry(to_wgs84, candidate["geometry"])), "properties": props})
            if candidate["positions"]:
                for number, (row, col, px, py, point_score) in enumerate(candidate["positions"], 1):
                    lon, lat = to_wgs84(px, py)
                    positions.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                                      "properties": {"candidate_id": props["candidate_id"], "position": number,
                                                     "score": round(point_score, 2), "status": "trial_position_not_engineered"}})
            sampled = candidate["sample_mask"]
            # Independent invariant checks over all output candidate cells.
            validation.append({"candidate_id": props["candidate_id"],
                               "excluded_cell_overlap": int((sampled & result["excluded"]).sum()),
                               "unknown_cell_overlap": int((sampled & ~result["known"]).sum()),
                               "below_threshold_cells": int((sampled & (score < settings["score_threshold"])).sum()),
                               "geometry_valid": bool(candidate["geometry"].is_valid)})
        if any(x["excluded_cell_overlap"] or x["unknown_cell_overlap"] or x["below_threshold_cells"] or not x["geometry_valid"] for x in validation):
            raise ValueError("Candidate geometry failed invariant checks")
        return features, positions, validation


def write_raster(path, array, grid, tags=None):
    with rasterio.open(path, "w", driver="GTiff", width=grid["width"], height=grid["height"],
                       count=1, dtype="float32", crs=grid["crs"], transform=rasterio.Affine(*grid["transform"]),
                       nodata=np.nan, compress="deflate", predictor=3) as output:
        output.write(array.astype("float32"), 1)
        if tags:
            output.update_tags(**tags)


def write_csv(path, rows):
    if not rows:
        path.write_text("candidate_id,status\n", encoding="utf-8")
        return
    columns = list(rows[0])
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            safe = {}
            for key, value in row.items():
                if isinstance(value, list):
                    value = "; ".join(str(x) for x in value)
                elif isinstance(value, dict):
                    value = "; ".join(f"{k}={v}" for k, v in value.items())
                if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
                    value = "'" + value
                safe[key] = value
            writer.writerow(safe)


def sensitivity(pilot, technology, baseline):
    output = []
    base = pilot.rules["scenarios"][technology]
    trials = []
    config = pilot.rules.get("sensitivity", {})
    for threshold in config.get("score_thresholds", [60, 70, 80]):
        settings = copy.deepcopy(base)
        settings["score_threshold"] = threshold
        trials.append((f"score_{threshold}", settings, {}))
    for value in (config.get("wind_buildings_buffer_m", [300, 550, 750]) if technology == "wind" else []):
        trials.append((f"building_proxy_{value}m", base, {"buildings_buffer_m": value}))
    for value in config.get("water_and_streams_buffer_m", [0, 30, 60]):
        trials.append((f"water_proxy_{value}m", base, {"water_buffer_m": value, "streams_buffer_m": value}))
    for name, technologies in config.get("alternate_weights", {}).items():
        settings = copy.deepcopy(base)
        settings["weights"] = technologies[technology]
        trials.append((name + "_weights", settings, {}))
    hectare = pilot.grid["cell_size_m"] ** 2 / 10000
    for name, settings, overrides in trials:
        result = pilot.evaluate(technology, settings=settings, overrides=overrides)
        intersection = int((result["selected"] & baseline["selected"]).sum())
        union = int((result["selected"] | baseline["selected"]).sum())
        output.append({"technology": technology, "trial": name,
                       "above_threshold_ha": round(float(result["selected"].sum() * hectare), 2),
                       "overlap_with_baseline_jaccard": round(intersection / union, 4) if union else None,
                       "new_ha": round(float((result["selected"] & ~baseline["selected"]).sum() * hectare), 2),
                       "lost_ha": round(float((baseline["selected"] & ~result["selected"]).sum() * hectare), 2)})
        print("Sensitivity", technology, name, flush=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", type=Path, default=DATA / "config" / "pilot_rules.json")
    parser.add_argument("--prepared", type=Path, default=DATA / "prepared" / "wellington_dufferin" / "preparation.json")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or ROOT / "outputs" / "screening" / datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S_UTC")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Run directory already contains results; choose a new output directory")
    output.mkdir(parents=True, exist_ok=True)
    rules, prepared = read_json(args.rules), read_json(args.prepared)
    if prepared["rules_sha256"] != sha256(args.rules):
        raise ValueError("Rules changed after preparation; rerun prepare.py to record the same grid/rules")
    pilot = Pilot(prepared, rules)
    report = {"created_utc": utc_now(), "status": "provisional_research_pilot", "pilot": rules["pilot"],
              "grid": pilot.grid, "sources_preparation": relative(args.prepared),
              "rules": relative(args.rules), "rules_sha256": sha256(args.rules),
              "preparation_sha256": sha256(args.prepared), "unavailable_layers": pilot.unavailable,
              "critical_gaps": rules.get("critical_gaps", []), "scenarios": {}, "validation": {}, "sensitivity": []}
    report["runtime"] = {"python": sys.version, "packages": {name: version(name) for name in
                           ["numpy", "rasterio", "shapely", "pyproj", "geopandas", "matplotlib"]}}
    write_json(output / "rules.json", rules)
    write_json(output / "source_preparation.json", prepared)
    for name in ["rasters", "vectors", "references"]:
        path = DATA / "manifests" / f"{name}.json"
        if path.exists():
            write_json(output / f"source_manifest_{name}.json", read_json(path))
    plot_results = {}
    for technology in ["wind", "solar"]:
        result = pilot.evaluate(technology)
        features, positions, validation = pilot.candidates(technology, result)
        write_json(output / f"{technology}_candidates.geojson", {"type": "FeatureCollection", "features": features})
        write_csv(output / f"{technology}_candidates.csv", [item["properties"] for item in features])
        if technology == "wind":
            write_json(output / "wind_trial_positions.geojson", {"type": "FeatureCollection", "features": positions})
        score = np.where(pilot.mask, result["score"], np.nan)
        # Score is diagnostic before exclusions. Status explicitly carries masks.
        write_raster(output / f"{technology}_score.tif", score, pilot.grid, {"meaning": "diagnostic_score_before_exclusions"})
        status = np.full(pilot.mask.shape, np.nan, dtype="float32")
        status[pilot.mask] = 1  # Unknown required numerical inputs.
        status[result["available"]] = 2  # Pass trial exclusions, below score.
        status[result["selected"]] = 3  # Provisional above threshold.
        status[result["excluded"]] = 0  # Chosen exclusion wins over score.
        write_raster(output / f"{technology}_status.tif", status, pilot.grid,
                     {"classes": "0=excluded;1=unknown;2=below_threshold;3=provisional_above_threshold"})
        result["summary"].update({"candidate_count": len(features),
                                  "candidate_area_ha": round(sum(f["properties"]["qualifying_area_ha"] for f in features), 2),
                                  "trial_position_count": len(positions) if technology == "wind" else None,
                                  "top_candidates": [f["properties"] for f in features[:10]]})
        report["scenarios"][technology] = result["summary"]
        report["validation"][technology] = validation
        report["sensitivity"].extend(sensitivity(pilot, technology, result))
        plot_results[technology] = {"status": status, "score": score, "features": features}
        print(technology, "candidate count", len(features), flush=True)
    report["map"] = check_map_unchanged()
    report["code_sha256"] = {relative(p): sha256(p) for p in sorted(Path(__file__).parent.glob("*.py"))}
    write_json(output / "run.json", report)
    write_csv(output / "sensitivity.csv", report["sensitivity"])
    from report import make_report
    make_report(output, report, plot_results, prepared)
    files = {file.name: sha256(file) for file in sorted(output.iterdir()) if file.is_file()}
    write_json(output / "checksums.json", files)
    print("Finished:", output / "Pilot Screening Report.html", flush=True)


if __name__ == "__main__":
    main()
