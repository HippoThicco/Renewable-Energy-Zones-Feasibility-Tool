"""Compare attribute-only K-means and spatially connected Ward zones offline.

The input table remains the evidence record. Cluster labels describe similarity;
they do not establish suitability, eligibility, renewable yield, or cost.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import platform
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEPENDENCIES = ROOT / ".clustering_dependencies"
if DEPENDENCIES.is_dir():
    sys.path.insert(0, str(DEPENDENCIES))

import numpy as np
import scipy
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
import sklearn
from sklearn.cluster import AgglomerativeClustering, KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score
from shapely.geometry import mapping, shape
from shapely import union_all
from threadpoolctl import threadpool_limits


NUMERIC_TYPES = {"number", "numeric", "float", "integer", "int", "float64", "int64"}
STRUCTURAL_COLUMNS = {"cell_id", "row", "col", "area_km2"}
METHOD_SOURCES = {
    "clustering": "https://scikit-learn.org/stable/modules/clustering.html",
    "connectivity": "https://scikit-learn.org/stable/modules/clustering.html#adding-connectivity-constraints",
    "scaling": "https://scikit-learn.org/stable/modules/generated/sklearn.preprocessing.StandardScaler.html",
    "partition_stability": "https://scikit-learn.org/stable/modules/generated/sklearn.metrics.adjusted_rand_score.html",
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def column_definitions(table: dict) -> dict[str, dict]:
    columns = table["columns"]
    if isinstance(columns, dict):
        return {k: (v if isinstance(v, dict) else {"type": v}) for k, v in columns.items()}
    return {item.get("key", item.get("name")): item for item in columns}


def is_missing(value: Any) -> bool:
    return value is None or value == "" or (isinstance(value, (float, np.floating)) and np.isnan(value))


def numeric_values(rows: list[dict], key: str) -> np.ndarray:
    values = []
    for row in rows:
        value = row.get(key)
        if is_missing(value):
            values.append(np.nan)
            continue
        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"Non-numeric value in {key} at {row.get('cell_id')}") from error
        if not np.isfinite(number):
            raise ValueError(f"Non-finite value in {key} at {row.get('cell_id')}")
        values.append(number)
    return np.asarray(values, dtype=np.float64)


def prepare_features(table: dict, *, omitted_families: tuple[str, ...] = ()) -> tuple[np.ndarray, dict]:
    """Keep observed units in the table; transform only a separate learning matrix.

    Each nonconstant numeric column is standardized. A categorical column is
    represented by centered one-hot values, not arbitrary numeric class codes.
    A family's complete block is divided by the square root of its total
    variance. Every retained family consequently has unit total variance.
    """
    rows, definitions = table["rows"], column_definitions(table)
    if len(rows) < 2:
        raise ValueError("At least two locations are required")
    groups = table["feature_groups"]
    if not isinstance(groups, dict) or not groups:
        raise ValueError("Explicit feature_groups are required")
    for family in omitted_families:
        if family not in groups:
            raise ValueError(f"Unknown omitted family: {family}")
    seen, blocks, family_records, feature_names = set(), [], {}, []
    for family, keys in groups.items():
        if not isinstance(keys, list) or not keys:
            raise ValueError(f"Feature family {family} must name its columns")
        duplicate = seen.intersection(keys)
        if duplicate or len(set(keys)) != len(keys):
            raise ValueError(f"Feature columns are repeated across families: {duplicate or family}")
        seen.update(keys)
        if family in omitted_families:
            family_records[family] = {"status": "omitted_for_sensitivity", "columns": keys}
            continue
        local_arrays, local_names, records = [], [], {}
        for key in keys:
            if key in STRUCTURAL_COLUMNS:
                raise ValueError(f"Structural field cannot silently become a similarity feature: {key}")
            if key not in definitions:
                raise ValueError(f"Column {key} lacks a definition")
            kind = definitions[key].get("type", "numeric")
            if kind in NUMERIC_TYPES:
                raw = numeric_values(rows, key)
                missing = np.isnan(raw)
                record = {"type": "numeric", "missing_count": int(missing.sum()),
                          "transform": "standardize_after_median_imputation; no logarithm or preference reversal"}
                if missing.all():
                    record["status"] = "dropped_all_missing; raw unknowns preserved"
                    records[key] = record
                    continue
                median = float(np.nanmedian(raw))
                imputed = np.where(missing, median, raw)
                mean, std = float(imputed.mean()), float(imputed.std(ddof=0))
                record.update({"imputation_median": median if missing.any() else None,
                               "mean_after_imputation": mean, "population_std": std})
                if std > 1e-12:
                    local_arrays.append((imputed - mean) / std)
                    local_names.append(key)
                    record["status"] = "retained"
                else:
                    record["status"] = "dropped_constant_observed_value"
                if missing.any():
                    # Missingness remains distinguishable from observed median values.
                    indicator = missing.astype(np.float64)
                    local_arrays.append(indicator - indicator.mean())
                    local_names.append(key + "__missing")
                    record["missing_indicator"] = True
                records[key] = record
            elif kind in {"categorical", "category", "string", "boolean", "bool"}:
                raw = [None if is_missing(row.get(key)) else str(row[key]) for row in rows]
                categories = sorted({v for v in raw if v is not None})
                if None in raw:
                    categories.append(None)
                record = {"type": "categorical", "missing_count": raw.count(None),
                          "encoding": "centered one-hot; class numbers have no assumed order",
                          "categories": categories}
                if len(categories) <= 1:
                    record["status"] = "dropped_all_missing" if categories == [None] else "dropped_constant"
                else:
                    record["status"] = "retained"
                    for category in categories:
                        values = np.asarray([v == category for v in raw], dtype=np.float64)
                        local_arrays.append(values - values.mean())
                        # JSON null is distinct from the observed string "null".
                        local_names.append(key + "=" + json.dumps(category, ensure_ascii=False))
                records[key] = record
            else:
                raise ValueError(f"Unsupported declared feature type {kind!r} for {key}")
        if not local_arrays:
            family_records[family] = {"status": "dropped_no_variable_evidence", "columns": records}
            continue
        block = np.column_stack(local_arrays)
        total_variance = float(block.var(axis=0, ddof=0).sum())
        if total_variance <= 1e-12:
            raise ValueError(f"No usable variance in {family}")
        divisor = float(np.sqrt(total_variance))
        block /= divisor
        blocks.append(block)
        feature_names.extend(local_names)
        family_records[family] = {"status": "retained", "columns": records,
                                 "output_features": local_names, "dimension_count": len(local_names),
                                 "unbalanced_total_variance": total_variance,
                                 "family_divisor": divisor,
                                 "balanced_total_variance": float(block.var(axis=0).sum())}
    if not blocks:
        raise ValueError("No variable observed evidence remains for clustering")
    matrix = np.column_stack(blocks)
    if not np.isfinite(matrix).all():
        raise ValueError("Non-finite transformed features")
    record = {"row_count": len(rows), "dimension_count": matrix.shape[1], "feature_names": feature_names,
              "families": family_records, "omitted_families": list(omitted_families),
              "family_influence": "Equal total variance per retained family; explicit research assumption, not suitability weights",
              "coordinates": "Excluded from similarity features; row/column adjacency constrains Ward",
              "missing_data": "Raw unknowns preserved. Partial numeric gaps use recorded medians plus missing indicators; all-missing columns are omitted, never cleared.",
              "raw_table_changed": False}
    return matrix, record


def grid_adjacency(rows: list[dict]) -> csr_matrix:
    lookup = {}
    identifiers = set()
    for i, row in enumerate(rows):
        coordinate = (row["row"], row["col"])
        if any(not isinstance(v, (int, np.integer)) for v in coordinate):
            raise ValueError("Grid row and col must be integers")
        if coordinate in lookup or row["cell_id"] in identifiers:
            raise ValueError("Duplicate cell_id or row/col coordinate")
        lookup[coordinate] = i
        identifiers.add(row["cell_id"])
    rr, cc = [], []
    for (row, col), i in lookup.items():
        for neighbour in ((row + 1, col), (row, col + 1)):
            j = lookup.get(neighbour)
            if j is not None:
                rr.extend((i, j))
                cc.extend((j, i))
    graph = csr_matrix((np.ones(len(rr), dtype=np.uint8), (rr, cc)), shape=(len(rows), len(rows)))
    components = connected_components(graph, directed=False, return_labels=False)
    if components != 1:
        raise ValueError(f"Pilot grid has {components} disconnected components; refusing automatic gap bridging")
    return graph


def canonical_labels(labels: np.ndarray, rows: list[dict]) -> np.ndarray:
    """Stable display numbers; no order or quality is implied by these IDs."""
    order = sorted(np.unique(labels), key=lambda label: min(str(rows[i]["cell_id"]) for i in np.flatnonzero(labels == label)))
    remap = {old: new + 1 for new, old in enumerate(order)}
    return np.asarray([remap[v] for v in labels], dtype=np.int32)


def fit_labels(matrix: np.ndarray, graph: csr_matrix, rows: list[dict], method: str, k: int, seed: int = 17) -> np.ndarray:
    if not 1 < k < len(rows):
        raise ValueError("Cluster count must be between 2 and row_count - 1")
    if connected_components(graph, directed=False, return_labels=False) != 1:
        raise ValueError("Disconnected adjacency is not admitted")
    with threadpool_limits(limits=1):
        if method == "ward":
            labels = AgglomerativeClustering(n_clusters=k, linkage="ward", connectivity=graph,
                                            compute_full_tree=True).fit_predict(matrix)
        elif method == "kmeans":
            labels = KMeans(n_clusters=k, random_state=seed, n_init=20, algorithm="lloyd", max_iter=500).fit_predict(matrix)
        else:
            raise ValueError(f"Unknown method: {method}")
    if len(np.unique(labels)) != k:
        raise ValueError(f"{method} returned fewer than {k} distinct clusters; inspect duplicate features")
    return canonical_labels(labels, rows)


def cluster_components(labels: np.ndarray, graph: csr_matrix) -> dict[int, int]:
    result = {}
    for label in np.unique(labels):
        indexes = np.flatnonzero(labels == label)
        result[int(label)] = int(connected_components(graph[indexes][:, indexes], directed=False, return_labels=False))
    return result


def model_metrics(matrix: np.ndarray, labels: np.ndarray, graph: csr_matrix, rows: list[dict]) -> dict:
    components = cluster_components(labels, graph)
    areas = np.asarray([sum(float(rows[i]["area_km2"]) for i in np.flatnonzero(labels == label)) for label in np.unique(labels)])
    within_ss = sum(float(np.square(matrix[labels == label] - matrix[labels == label].mean(axis=0)).sum()) for label in np.unique(labels))
    with threadpool_limits(limits=1):
        silhouette = float(silhouette_score(matrix, labels, sample_size=min(1200, len(rows)), random_state=17))
    return {"cluster_count": len(components), "spatial_components_total": sum(components.values()),
            "disconnected_cluster_count": sum(n > 1 for n in components.values()),
            "cluster_components": {str(k): v for k, v in components.items()},
            "area_km2_min": float(areas.min()), "area_km2_median": float(np.median(areas)),
            "area_km2_max": float(areas.max()), "within_cluster_sum_squares": within_ss,
            "silhouette": silhouette, "silhouette_sample_size": min(1200, len(rows)),
            "interpretation": "Descriptive partition diagnostics, not scores for siting, renewable potential or legal feasibility"}


def summaries(table: dict, matrix: np.ndarray, labels: np.ndarray, graph: csr_matrix) -> tuple[list, list]:
    rows, definitions = table["rows"], column_definitions(table)
    numeric = {k: numeric_values(rows, k) for k, d in definitions.items() if d.get("type") in NUMERIC_TYPES and k not in STRUCTURAL_COLUMNS}
    categorical = [k for k, d in definitions.items() if d.get("type") in {"categorical", "category", "boolean", "bool"}]
    component_counts = cluster_components(labels, graph)
    records, examples = [], []
    for label in np.unique(labels):
        indexes = np.flatnonzero(labels == label)
        means, observed_counts = {}, {}
        for key, values in numeric.items():
            subset = values[indexes]
            finite = np.isfinite(subset)
            means[key] = float(subset[finite].mean()) if finite.any() else None
            observed_counts[key] = int(finite.sum())
        categories = {}
        for key in categorical:
            counts = {}
            for i in indexes:
                category = "[missing]" if is_missing(rows[i].get(key)) else str(rows[i][key])
                counts[category] = counts.get(category, 0) + 1
            categories[key] = {value: count / len(indexes) for value, count in sorted(counts.items())}
        center = matrix[indexes].mean(axis=0)
        distances = np.linalg.norm(matrix[indexes] - center, axis=1)
        example_index = int(indexes[int(np.argmin(distances))])
        records.append({"cluster_id": int(label), "cell_count": len(indexes),
                        "area_km2": sum(float(rows[i]["area_km2"]) for i in indexes),
                        "n_components": component_counts[int(label)], "means": means,
                        "numeric_observed_counts": observed_counts, "categories": categories})
        examples.append({"cluster_id": int(label), "cell_id": rows[example_index]["cell_id"],
                         "row_index": example_index, "distance_to_attribute_centroid": float(distances.min()),
                         "selection": "Observed cell closest to the cluster's transformed attribute mean; not a preferred development site",
                         "attributes": rows[example_index]})
    return records, examples


def write_geometries(run: Path, table: dict, models: dict, records: dict) -> dict:
    collection = json.loads((run / "cells.geojson").read_text(encoding="utf-8"))
    cells = {}
    for feature in collection["features"]:
        identifier = feature["properties"]["cell_id"]
        if identifier in cells:
            raise ValueError("Duplicate cell geometry")
        geometry = shape(feature["geometry"])
        if geometry.is_empty or not geometry.is_valid:
            raise ValueError(f"Invalid cell geometry: {identifier}")
        cells[identifier] = geometry
    expected = {row["cell_id"] for row in table["rows"]}
    if set(cells) != expected:
        raise ValueError("Geometry/table cell IDs differ")
    features = []
    for model_id, model in models.items():
        labels = np.asarray(model["labels"])
        summaries_by_label = {r["cluster_id"]: r for r in records[model_id]}
        for label in np.unique(labels):
            members = [cells[table["rows"][i]["cell_id"]] for i in np.flatnonzero(labels == label)]
            geometry = union_all(members)
            if not geometry.is_valid or geometry.is_empty:
                raise ValueError(f"Invalid dissolved cluster: {model_id}/{label}")
            summary = summaries_by_label[int(label)]
            features.append({"type": "Feature", "properties": {
                "model_id": model_id, "method": model["method"], "k": model["k"],
                **{key: summary[key] for key in ("cluster_id", "cell_count", "area_km2", "n_components")},
                "interpretation": "Attribute cluster; not a buildable zone"}, "geometry": mapping(geometry)})
    result = {"type": "FeatureCollection", "name": "REZ research clusters from exact member-cell unions", "features": features}
    write_json(run / "clusters.geojson", result)
    return {"geometry": "Exact union of member-cell footprints; no convex hull, gap filling or smoothing",
            "feature_count": len(features), "cell_count": len(cells), "all_geometries_valid": True}


def cluster_run(run: Path) -> dict:
    run = run.resolve()
    table_path = run / "location_table.json"
    table = json.loads(table_path.read_text(encoding="utf-8"))
    rows = table["rows"]
    table_before, cells_before = digest(table_path), digest(run / "cells.geojson")
    matrix, preprocessing = prepare_features(table)
    graph = grid_adjacency(rows)
    models, summary_records, examples = {}, {}, {}
    for method in ("ward", "kmeans"):
        for k in (6, 10, 14):
            model_id = f"{method}_k{k}"
            labels = fit_labels(matrix, graph, rows, method, k, seed=17)
            metrics = model_metrics(matrix, labels, graph, rows)
            if method == "ward" and metrics["disconnected_cluster_count"]:
                raise AssertionError("Ward produced a disconnected cluster despite graph constraint")
            models[model_id] = {"method": method, "k": k, "seed": 17 if method == "kmeans" else None,
                                "labels": labels.tolist(), "metrics": metrics}
            summary_records[model_id], examples[model_id] = summaries(table, matrix, labels, graph)
    stability = []
    baseline = np.asarray(models["kmeans_k10"]["labels"])
    for seed in (29, 43):
        labels = fit_labels(matrix, graph, rows, "kmeans", 10, seed=seed)
        stability.append({"seed": seed, "adjusted_rand_vs_seed17": float(adjusted_rand_score(baseline, labels)),
                          "labels": labels.tolist(), "metrics": model_metrics(matrix, labels, graph, rows)})
    retained = [key for key, value in preprocessing["families"].items() if value["status"] == "retained"]
    resource_families = [key for key in retained if "resource" in key.lower()]
    if not resource_families:
        raise ValueError("Name the renewable-resource family explicitly to run the declared sensitivity")
    omitted = resource_families[0]
    reduced, reduced_record = prepare_features(table, omitted_families=(omitted,))
    sensitivity_labels = fit_labels(reduced, graph, rows, "ward", 10)
    sensitivity = {"experiment": "Omit the renewable-resource feature family, retain all cells and other families",
                   "omitted_family": omitted, "baseline_model": "ward_k10", "labels": sensitivity_labels.tolist(),
                   "adjusted_rand_vs_primary": float(adjusted_rand_score(models["ward_k10"]["labels"], sensitivity_labels)),
                   "preprocessing": reduced_record,
                   "metrics": model_metrics(reduced, sensitivity_labels, graph, rows),
                   "interpretation": "Sensitivity of zone membership to this feature family; neither result is ground truth"}
    geometry_record = write_geometries(run, table, models, summary_records)
    columns = list(rows[0])
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    with (run / "location_clusters.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns + ["ward_cluster", "kmeans_cluster"])
        writer.writeheader()
        for i, row in enumerate(rows):
            writer.writerow({**row, "ward_cluster": models["ward_k10"]["labels"][i],
                             "kmeans_cluster": models["kmeans_k10"]["labels"][i]})
    assert digest(table_path) == table_before and digest(run / "cells.geojson") == cells_before
    result = {
        "metadata": {"schema_version": 1, "row_count": len(rows), "row_order": "Identical to location_table.json rows",
                     "cluster_ids": "1-based display identifiers ordered by smallest member cell ID; no ranking",
                     "primary_k": 10, "k_choices": [6, 10, 14], "selection": "Illustrative comparison, not optimized to a desired result",
                     "all_input_rows_retained": True, "eligibility_filter_applied": False, "suitability_scoring_enabled": False,
                     "connectivity": "Four-edge row/col neighbours; one connected input graph; disconnected inputs rejected",
                     "kmeans": "Same transformed attributes as Ward, no adjacency restriction; seed17/n_init20/max_iter500",
                     "ward": "Ward variance-minimizing merges restricted to adjacent cells/clusters",
                     "geometry": geometry_record, "table_sha256": table_before, "cells_sha256": cells_before,
                     "input_table_metadata": table.get("metadata", {}),
                     "code_sha256": digest(Path(__file__)),
                     "versions": {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__, "scikit_learn": sklearn.__version__},
                     "method_sources": METHOD_SOURCES,
                     "limits": ["These are descriptive research zones, not approved or potentially buildable sites.",
                                "Screening exclusions remain attributes and are not averaged into permission.",
                                "Equal family influence, grid resolution and cluster count are modelling assumptions.",
                                "Resources retain native source precision; extra cells do not create additional measurement detail.",
                                "No minimum zone area, renewable yield, MW, cost estimate or site ranking is imposed."]},
        "preprocessing": preprocessing, "primary": {"ward": "ward_k10", "kmeans": "kmeans_k10"},
        "models": models, "cluster_summaries": summary_records, "representative_examples": examples,
        "kmeans_seed_stability": {"baseline_seed": 17, "comparisons": stability}, "sensitivity": sensitivity}
    write_json(run / "clustering.json", result)
    print(f"Clustered {len(rows):,} locations into six comparison models; primary Ward has 10 connected zones.")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args()
    cluster_run(args.run)


if __name__ == "__main__":
    main()
