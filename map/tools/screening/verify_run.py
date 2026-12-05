"""Independently check exported pilot polygons against saved vector constraints."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import geopandas as gpd
import numpy as np
from pyproj import Transformer
import rasterio
from shapely import STRtree, intersection, area
from shapely.geometry import shape
from shapely.ops import transform as transform_geometry

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import check_map_unchanged, owned, read_json, sha256, write_json


def verify(output):
    run = read_json(output / "run.json")
    rules = read_json(output / "rules.json")
    prepared = read_json(output / "source_preparation.json")
    failures = []
    # Exporting through WGS84 and back can create sub-square-metre slivers on
    # touching boundaries. One square metre is 0.01% of one 100 m grid cell.
    geometry_roundtrip_tolerance_m2 = 1.0
    checksums = read_json(output / "checksums.json")
    for name, expected in checksums.items():
        if not (output / name).exists() or sha256(output / name) != expected:
            failures.append(f"Output checksum changed: {name}")
    if sha256(output / "rules.json") != run["rules_sha256"]:
        # The saved JSON uses the same canonical formatter as the config.
        if rules != read_json(owned(run["rules"])):
            failures.append("Run rule snapshot does not match recorded configuration")
    project = Transformer.from_crs(4326, prepared["grid"]["crs"], always_xy=True).transform
    study = shape(prepared["grid"]["region"])
    frames = {name: gpd.read_file(owned(record["path"])) for name, record in prepared["layers"].items()
              if record.get("status") == "ok" and record["path"].endswith(".gpkg")}
    report = {"map": check_map_unchanged(), "scenarios": {}, "failures": failures,
              "geometry_roundtrip_tolerance_m2": geometry_roundtrip_tolerance_m2,
              "interpretation": "Independent geometry/point checks, not field, ecological, legal or connection verification."}
    for technology in ["wind", "solar"]:
        source = read_json(output / f"{technology}_candidates.geojson")["features"]
        polygons = [transform_geometry(project, shape(feature["geometry"])) for feature in source]
        buffers = {**rules["exclusions"]["shared"], **rules["exclusions"][technology]}
        checked_layers = {}
        for layer in ["water", "streams", "wetlands", "protected", "roads", "buildings", "airports", "built_up"]:
            if layer not in frames:
                continue
            geometries = frames[layer].geometry.to_numpy()
            distance = buffers.get(layer + "_buffer_m", 0)
            if distance:
                geometries = frames[layer].geometry.buffer(distance).to_numpy()
            geometries = [g for g in geometries if not g.is_empty and g.intersects(study)]
            tree = STRtree(geometries)
            overlap_m2 = 0.0
            for polygon in polygons:
                matches = tree.query(polygon, predicate="intersects")
                if len(matches):
                    overlap_m2 += float(area(intersection([geometries[i] for i in matches], polygon)).sum())
            checked_layers[layer] = overlap_m2
            if overlap_m2 > geometry_roundtrip_tolerance_m2:
                failures.append(f"{technology}: exported geometry overlaps {layer} exclusion by {overlap_m2:.3f} m²")
        outside = sum(g.difference(study).area for g in polygons)
        if outside > geometry_roundtrip_tolerance_m2:
            failures.append(f"{technology}: geometry outside exact study region")
        for feature, polygon in zip(source, polygons):
            if abs(polygon.area / 10000 - feature["properties"]["qualifying_area_ha"]) > .015:
                failures.append(f"Area mismatch: {feature['properties']['candidate_id']}")
            if "PROVISIONAL" not in feature["properties"]["status"]:
                failures.append(f"Unqualified candidate status: {feature['properties']['candidate_id']}")
        sampled = []
        with rasterio.open(output / f"{technology}_status.tif") as status:
            for feature in source[:10]:
                props = feature["properties"]
                x, y = project(props["representative_longitude"], props["representative_latitude"])
                value = float(next(status.sample([(x, y)]))[0])
                sampled.append({"candidate_id": props["candidate_id"], "status_value": value})
                if value != 3:
                    failures.append(f"Representative point is not selected: {props['candidate_id']}")
        report["scenarios"][technology] = {"candidate_count": len(polygons), "outside_study_m2": outside,
                                            "exact_vector_overlap_m2": checked_layers, "sampled_points": sampled}
    positions = read_json(output / "wind_trial_positions.geojson")["features"]
    by_candidate = {}
    for feature in positions:
        by_candidate.setdefault(feature["properties"]["candidate_id"], []).append(project(*feature["geometry"]["coordinates"]))
    spacing = rules["scenarios"]["wind"]["turbine_spacing_m"]
    minimum = None
    for name, coordinates in by_candidate.items():
        values = np.asarray(coordinates)
        distances = np.sqrt(((values[:, None, :] - values[None, :, :]) ** 2).sum(axis=2))
        np.fill_diagonal(distances, np.inf)
        closest = float(distances.min())
        if closest < spacing - .001:
            failures.append(f"Trial spacing violated: {name}")
        minimum = closest if minimum is None else min(minimum, closest)
    report["scenarios"]["wind"]["minimum_within_candidate_spacing_m"] = minimum
    report["passed"] = not failures
    write_json(output / "independent_verification.json", report)
    print("Independent verification:", "PASSED" if not failures else failures, flush=True)
    return 0 if not failures else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    raise SystemExit(verify(parser.parse_args().run))
