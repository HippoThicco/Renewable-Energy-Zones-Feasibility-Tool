"""Build candidate tables, Connected Ward + HDBSCAN REZ clusters, and Folium viewer.

Operates on a completed `run_osm_reviewed_pilot.py` screening run without mutating
any historical runs, pointers, or main-map files.
"""
from __future__ import annotations

import argparse
import base64
import csv
from datetime import datetime
from html import escape
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote
from zoneinfo import ZoneInfo

import folium
from branca.element import Element
import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image
import pyogrio
from pyproj import Transformer
import rasterio
from shapely.geometry import mapping, shape
from shapely.ops import transform as project
import shapely

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".clustering_dependencies"))
sys.path.insert(0, str(ROOT / "tools/clustering"))
sys.path.insert(0, str(ROOT / "tools/screening"))
sys.path.insert(0, str(ROOT))

from sklearn.cluster import HDBSCAN  # noqa: E402
from sklearn.metrics import pairwise_distances  # noqa: E402

from build_map import carto_browser_key, data_url  # noqa: E402
from build_screened_report import COLORS, CSS, parent_geojson, screening_images  # noqa: E402
from build_screened_table import ScreenedBuilder  # noqa: E402
from cluster_locations import column_definitions, connected_components  # noqa: E402
from cluster_screened import (  # noqa: E402
    canonical,
    feature_partition,
    geographic_partition,
    graph_from_raster,
    summaries,
    weighted_features,
)
from common import check_map_unchanged, sha256, write_json  # noqa: E402

MW_PER_KM2 = {"solar": 35.0, "wind": 4.0}


def patch_level_hdbscan(
    rows: list[dict],
    x_feat: np.ndarray,
    weights: np.ndarray,
    components: np.ndarray,
    alpha: float = 0.35,
) -> tuple[np.ndarray, dict]:
    """Run blended Spatial + Feature HDBSCAN across contiguous viable patches.

    Every 4-connected viable patch stays intact (never split mid-field into noise),
    while dense corridors of nearby patches with similar attributes merge into
    multi-patch REZ zones and lone isolated patches receive label 0 (outlier).
    """
    n = len(rows)
    if n == 0:
        return np.empty(0, dtype=int), {"status": "empty", "rez_count": 0, "outlier_patch_count": 0}

    unique_patches = np.unique(components)
    n_patches = len(unique_patches)

    patch_xy = np.zeros((n_patches, 2), dtype=float)
    patch_feat = np.zeros((n_patches, x_feat.shape[1]), dtype=float)
    patch_area = np.zeros(n_patches, dtype=float)

    for idx, comp_id in enumerate(unique_patches):
        members = np.flatnonzero(components == comp_id)
        w = weights[members]
        patch_area[idx] = float(w.sum())
        xy = np.asarray([[rows[m]["easting_m"], rows[m]["northing_m"]] for m in members], dtype=float) / 1000.0
        patch_xy[idx] = np.average(xy, axis=0, weights=w)
        if x_feat.shape[1]:
            patch_feat[idx] = np.average(x_feat[members], axis=0, weights=w)

    if n_patches < 4:
        # Too few patches for density estimation: treat each patch as a standalone candidate zone
        patch_labels = np.arange(1, n_patches + 1, dtype=int)
        node_labels = np.zeros(n, dtype=int)
        for idx, comp_id in enumerate(unique_patches):
            node_labels[components == comp_id] = int(patch_labels[idx])
        return node_labels, {
            "status": "small_patch_count_direct_zones",
            "alpha_attribute_weight": alpha,
            "patch_count": int(n_patches),
            "rez_count": int(n_patches),
            "outlier_patch_count": 0,
            "outlier_area_km2": 0.0,
        }

    d_geo = pairwise_distances(patch_xy, metric="euclidean")
    pos_geo = d_geo[d_geo > 0]
    s_geo = float(np.median(pos_geo)) if len(pos_geo) else 1.0

    if x_feat.shape[1] > 0:
        d_attr = pairwise_distances(patch_feat, metric="euclidean")
        pos_attr = d_attr[d_attr > 0]
        s_attr = float(np.median(pos_attr)) if len(pos_attr) else 1.0
        d_blend = (1.0 - alpha) * (d_geo / max(s_geo, 1e-9)) + alpha * (d_attr / max(s_attr, 1e-9))
    else:
        s_attr = None
        d_blend = d_geo / max(s_geo, 1e-9)

    min_cluster_size = max(3 if n_patches >= 6 else 2, min(5, n_patches // 4))
    min_samples = max(2, min(3, min_cluster_size))

    model = HDBSCAN(
        min_cluster_size=min_cluster_size,
        min_samples=min_samples,
        metric="precomputed",
        cluster_selection_method="eom",
    )
    raw_patch_labels = model.fit_predict(d_blend)

    # Remap >=0 to canonical 1..K ordered by largest total REZ area; keep -1 as 0 (outlier/standalone)
    clustered_ids = sorted(
        [cid for cid in np.unique(raw_patch_labels) if cid >= 0],
        key=lambda cid: -float(patch_area[raw_patch_labels == cid].sum()),
    )
    remap = {cid: rank + 1 for rank, cid in enumerate(clustered_ids)}
    mapped_patch_labels = np.array([remap.get(int(v), 0) for v in raw_patch_labels], dtype=int)

    node_labels = np.zeros(n, dtype=int)
    for idx, comp_id in enumerate(unique_patches):
        node_labels[components == comp_id] = int(mapped_patch_labels[idx])

    outlier_patches = int(np.sum(mapped_patch_labels == 0))
    outlier_area = float(patch_area[mapped_patch_labels == 0].sum())

    return node_labels, {
        "status": "fitted",
        "alpha_attribute_weight": alpha,
        "geo_scale_median_km": round(s_geo, 4),
        "attr_scale_median": round(s_attr, 4) if s_attr is not None else None,
        "min_cluster_size": int(min_cluster_size),
        "min_samples": int(min_samples),
        "patch_count": int(n_patches),
        "rez_count": len(clustered_ids),
        "outlier_patch_count": outlier_patches,
        "outlier_fragment_count": int(np.sum(node_labels == 0)),
        "outlier_area_km2": round(outlier_area, 4),
        "clustered_area_km2": round(float(patch_area[mapped_patch_labels > 0].sum()), 4),
    }


def hdbscan_summaries(
    table: dict,
    matrix: np.ndarray,
    weights: np.ndarray,
    node_labels: np.ndarray,
    graph,
    tech: str,
) -> list[dict]:
    rows, definitions = table["rows"], column_definitions(table)
    numeric = [
        key
        for keys in table["feature_groups"].values()
        for key in keys
        if definitions[key].get("type", "numeric") in {"number", "numeric", "float", "int", "integer"}
    ]
    out = []
    # Include positive REZ clusters 1..K first, plus cluster_id=0 if outliers exist
    present = sorted([int(g) for g in np.unique(node_labels) if g > 0])
    if np.any(node_labels == 0):
        present.append(0)

    for g in present:
        ids = np.flatnonzero(node_labels == g)
        means = {}
        for key in numeric:
            vals = np.array([np.nan if rows[i].get(key) is None else float(rows[i][key]) for i in ids])
            valid = np.isfinite(vals)
            means[key] = float(np.average(vals[valid], weights=weights[ids][valid])) if valid.any() else None
        if matrix.shape[1]:
            centroid = np.average(matrix[ids], axis=0, weights=weights[ids])
            rep = ids[int(np.argmin(np.sum((matrix[ids] - centroid) ** 2, axis=1)))]
        else:
            rep = ids[int(np.argmax(weights[ids]))]
        area_km2 = float(weights[ids].sum())
        out.append({
            "cluster_id": int(g),
            "is_outlier_pool": bool(g == 0),
            "zone_label": "Standalone / Outlier Patches (Unclustered)" if g == 0 else f"HDBSCAN REZ {g}",
            "node_count": int(len(ids)),
            "cell_count": int(len(ids)),
            "area_km2": area_km2,
            "est_capacity_mw": round(area_km2 * MW_PER_KM2[tech], 2),
            "n_components": int(connected_components(graph[ids][:, ids], directed=False, return_labels=False)),
            "geographic_group_id": None,
            "means": means,
            "representative_cell_id": rows[rep]["cell_id"],
            "representative_row_index": int(rep),
        })
    return out


def enrich_osm_grid_distances(folder: Path, screening_dir: Path) -> None:
    """Append OSM substation and HV power-line distance columns when available."""
    gpkg = screening_dir / "osm_power_context.gpkg"
    table_path = folder / "location_table.json"
    if not gpkg.exists() or not table_path.exists():
        return
    table = json.loads(table_path.read_text())
    rows = table["rows"]
    if not rows:
        return

    layers = set(pyogrio.list_layers(gpkg)[:, 0].tolist())
    pts = shapely.points([r["easting_m"] for r in rows], [r["northing_m"] for r in rows])

    added = False
    for layer_name, col_key, label_txt in [
        ("power_polygons", "nearest_osm_substation_km", "Nearest OSM Substation / Plant Polygon"),
        ("power_lines", "nearest_osm_power_line_km", "Nearest OSM HV Transmission Line"),
    ]:
        if layer_name not in layers:
            continue
        gdf = pyogrio.read_dataframe(gpkg, layer=layer_name)
        if gdf.empty:
            continue
        union_geom = shapely.union_all(gdf.geometry.array)
        dists_km = shapely.distance(pts, union_geom) / 1000.0
        for r, d in zip(rows, dists_km):
            r[col_key] = round(float(d), 4)
        table["columns"].append({
            "key": col_key,
            "label": label_txt,
            "unit": "km",
            "description": f"Euclidean distance from fragment representative point to nearest OpenStreetMap {layer_name} feature.",
            "source": "OpenStreetMap (ODbL 1.0)",
            "role": "context",
            "type": "numeric",
            "clustering_family": "",
            "missing_count": 0,
        })
        added = True

    if added:
        table_path.write_text(json.dumps(table, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
        pd.DataFrame(rows).to_csv(folder / "Candidate Locations.csv", index=False, float_format="%.12g")
        pd.DataFrame(table["columns"]).to_csv(folder / "Column Dictionary.csv", index=False)


def cluster_technology_with_hdbscan(folder: Path, groups: int = 8, subgroups: int = 2, min_fragments: int = 4, seed: int = 17) -> dict:
    table = json.loads((folder / "location_table.json").read_text())
    rows, tech = table["rows"], folder.name
    settings = {
        "geographic_groups_requested": groups,
        "coordinate_seed": seed,
        "feature_subgroups_per_connected_patch": subgroups,
        "minimum_fragments_for_feature_split": min_fragments,
        "hdbscan_alpha": 0.35,
        "illustrative_mw_per_km2": MW_PER_KM2[tech],
    }
    result = {
        "metadata": {
            "technology": tech,
            "settings": settings,
            "candidate_count": len(rows),
            "scoring_enabled": False,
            "ranking_enabled": False,
        },
        "models": {},
        "cluster_summaries": {},
        "diagnostics": {},
    }

    if not rows:
        for m in ("geographic", "two_stage", "hdbscan"):
            result["models"][m] = {"labels": []}
            result["cluster_summaries"][m] = []
        result["diagnostics"] = {
            "geographic_group_count": 0,
            "feature_group_count": 0,
            "hdbscan_rez_count": 0,
            "hdbscan_outlier_patches": 0,
            "connected_component_count": 0,
            "largest_patch_km2": 0.0,
            "candidate_area_km2": 0.0,
            "est_total_capacity_mw": 0.0,
        }
        write_json(folder / "clustering.json", result)
        write_json(folder / "clusters.geojson", {"type": "FeatureCollection", "features": []})
        export_all_tables(folder, table, result)
        return result

    weights = np.asarray([r["area_km2"] for r in rows], dtype=float)
    with rasterio.open(folder / "node_labels.tif") as ds:
        grid = ds.read(1)
    graph = graph_from_raster(grid, len(rows))
    n_components, components = connected_components(graph, directed=False)
    x_feat, prep = weighted_features(table, weights)

    geographic = geographic_partition(rows, weights, groups, seed)
    ward_labels, history = feature_partition(x_feat, weights, graph, geographic, subgroups, min_fragments)
    hdb_labels, hdb_info = patch_level_hdbscan(rows, x_feat, weights, components, alpha=0.35)

    result["preprocessing"] = prep
    result["hdbscan_details"] = hdb_info
    for name, vals in [("geographic", geographic), ("two_stage", ward_labels)]:
        result["models"][name] = {"labels": vals.tolist()}
        sums = summaries(table, x_feat, weights, vals, graph, geographic)
        for s in sums:
            s["est_capacity_mw"] = round(s["area_km2"] * MW_PER_KM2[tech], 2)
            s["zone_label"] = f"{'Geographic' if name == 'geographic' else 'Ward Feature'} Group {s['cluster_id']}"
        result["cluster_summaries"][name] = sums

    result["models"]["hdbscan"] = {"labels": hdb_labels.tolist()}
    result["cluster_summaries"]["hdbscan"] = hdbscan_summaries(table, x_feat, weights, hdb_labels, graph, tech)
    result["feature_merge_history"] = history
    result["diagnostics"] = {
        "geographic_group_count": int(len(np.unique(geographic))),
        "feature_group_count": int(len(np.unique(ward_labels))),
        "hdbscan_rez_count": int(hdb_info["rez_count"]),
        "hdbscan_outlier_patches": int(hdb_info["outlier_patch_count"]),
        "connected_component_count": int(n_components),
        "largest_patch_km2": float(max(weights[components == c].sum() for c in np.unique(components))),
        "candidate_area_km2": float(weights.sum()),
        "est_total_capacity_mw": round(float(weights.sum()) * MW_PER_KM2[tech], 2),
    }

    cells = json.loads((folder / "cells.geojson").read_text())["features"]
    to_metric = Transformer.from_crs("EPSG:4326", table["metadata"]["crs"], always_xy=True)
    to_wgs84 = Transformer.from_crs(table["metadata"]["crs"], "EPSG:4326", always_xy=True)
    by_id = {
        f["properties"]["cell_id"]: shapely.set_precision(project(to_metric.transform, shape(f["geometry"])), 0.001)
        for f in cells
    }
    geometries = np.asarray([by_id[r["cell_id"]] for r in rows], dtype=object)

    features = []
    for name, vals in [("geographic", geographic), ("two_stage", ward_labels), ("hdbscan", hdb_labels)]:
        for summary in result["cluster_summaries"][name]:
            ix = np.flatnonzero(vals == summary["cluster_id"])
            geom = project(to_wgs84.transform, shapely.union_all(geometries[ix]))
            features.append({
                "type": "Feature",
                "geometry": mapping(geom),
                "properties": dict(summary, technology=tech, model_id=name),
            })

    write_json(folder / "clustering.json", result)
    write_json(folder / "clusters.geojson", {"type": "FeatureCollection", "features": features})
    export_all_tables(folder, table, result)
    return result


def export_all_tables(folder: Path, table: dict, result: dict) -> None:
    rows = table["rows"]
    keys = ["geographic_group_id", "ward_feature_group_id", "hdbscan_rez_id"] + [c["key"] for c in table["columns"]]
    with (folder / "Location Clusters.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        writer.writeheader()
        for i, row in enumerate(rows):
            hdb_val = result["models"]["hdbscan"]["labels"][i]
            writer.writerow(dict(
                row,
                geographic_group_id=result["models"]["geographic"]["labels"][i],
                ward_feature_group_id=result["models"]["two_stage"]["labels"][i],
                hdbscan_rez_id="OUTLIER" if hdb_val == 0 else hdb_val,
            ))

    sum_fields = [
        "stage", "cluster_id", "zone_label", "geographic_group_id",
        "node_count", "n_components", "area_km2", "est_capacity_mw", "representative_cell_id",
    ]
    with (folder / "Cluster Summary.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=sum_fields)
        writer.writeheader()
        for stage, summaries_ in result["cluster_summaries"].items():
            for s in summaries_:
                writer.writerow({k: stage if k == "stage" else s.get(k) for k in sum_fields})


def make_before_after_figure(run: Path, screening_run: Path, payload: dict) -> None:
    study_cfg = json.loads((screening_run / "Study Config.json").read_text())
    old_screen_dir = ROOT / study_cfg["old_screening_run"]

    with TemporaryDirectory(prefix="rez-osm-fig-") as temp:
        os.environ["MPLCONFIGDIR"] = temp
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.colors import ListedColormap
        from matplotlib.patches import Patch

        fig, axes = plt.subplots(2, 4, figsize=(19, 10.5), facecolor="#f5f8fa")
        for row_idx, tech in enumerate(["wind", "solar"]):
            data = payload[tech]
            meta = data["table"]["metadata"]
            bounds = meta["bounds_projected"]
            extent = [bounds[0] / 1000, bounds[2] / 1000, bounds[1] / 1000, bounds[3] / 1000]

            with rasterio.open(old_screen_dir / f"{tech}_status.tif") as ds:
                old_status = ds.read(1)
            with rasterio.open(run / tech / "status.tif") as ds:
                new_status = ds.read(1)
            with rasterio.open(run / tech / "node_labels.tif") as ds:
                nodes = ds.read(1)

            old_km2 = float(np.count_nonzero(old_status == 3)) * 0.0004
            new_km2 = float(np.count_nonzero(new_status == 3)) * 0.0004

            # Col 0: Old Nov 27 screen
            ax0 = axes[row_idx, 0]
            ax0.imshow(old_status, cmap=ListedColormap(["white", "#c54d4c", "#e1a937", "#42946f"]), vmin=0, vmax=3, extent=extent, interpolation="nearest")
            ax0.set_title(f"{tech.title()} · BEFORE (Nov 27)\n{old_km2:.2f} km² green (incl. urban fragments)", fontsize=11, fontweight="bold", color="#123c5c")
            ax0.set_ylabel("Northing (km)", fontsize=9)

            # Col 1: New OSM + Clearances + Min Patch screen
            ax1 = axes[row_idx, 1]
            ax1.imshow(new_status, cmap=ListedColormap(["white", "#c54d4c", "#e1a937", "#1b8a5a"]), vmin=0, vmax=3, extent=extent, interpolation="nearest")
            min_ha = study_cfg["osm_rules"][f"min_patch_{tech}_ha"]
            ax1.set_title(f"{tech.title()} · AFTER (OSM + ≥{min_ha:g} ha)\n{new_km2:.2f} km² clean buildable land", fontsize=11, fontweight="bold", color="#123c5c")

            # Col 2 & 3: Connected Ward & HDBSCAN
            for col_idx, (stage, stage_label) in enumerate([("two_stage", "Connected Ward"), ("hdbscan", "HDBSCAN REZ Zones")], start=2):
                ax = axes[row_idx, col_idx]
                ax.imshow(np.where(new_status == 3, 0, new_status), cmap=ListedColormap(["#edf3f5", "#ead3d2", "#f2e3bd"]), vmin=0, vmax=2, extent=extent, interpolation="nearest")
                labels = data["clustering"]["models"][stage]["labels"]
                if labels:
                    lookup = np.asarray([0, *labels], dtype="int32")
                    labelled = lookup[nodes]
                    # For HDBSCAN, label 0 = outlier patch (grey-slate), >0 = REZ cluster
                    if stage == "hdbscan":
                        out_mask = (nodes > 0) & (labelled == 0)
                        if out_mask.any():
                            ax.imshow(np.ma.masked_where(~out_mask, np.zeros_like(nodes)), cmap=ListedColormap(["#6c7a86"]), extent=extent, interpolation="nearest")
                        cl_mask = (nodes > 0) & (labelled > 0)
                        if cl_mask.any():
                            ax.imshow(np.ma.masked_where(~cl_mask, (labelled - 1) % len(COLORS)), cmap=ListedColormap(COLORS), vmin=0, vmax=len(COLORS) - 1, extent=extent, interpolation="nearest")
                        n_rez = data["clustering"]["diagnostics"]["hdbscan_rez_count"]
                        n_out = data["clustering"]["diagnostics"]["hdbscan_outlier_patches"]
                        ax.set_title(f"{tech.title()} · {stage_label}\n{n_rez} REZ zones + {n_out} outlier patches", fontsize=11, fontweight="bold", color="#123c5c")
                    else:
                        ax.imshow(np.ma.masked_where(nodes == 0, (labelled - 1) % len(COLORS)), cmap=ListedColormap(COLORS), vmin=0, vmax=len(COLORS) - 1, extent=extent, interpolation="nearest")
                        n_grp = data["clustering"]["diagnostics"]["feature_group_count"]
                        ax.set_title(f"{tech.title()} · {stage_label}\n{n_grp} connected feature groups", fontsize=11, fontweight="bold", color="#123c5c")
                else:
                    ax.text(0.5, 0.5, f"0 patches ≥ {min_ha:g} ha\nsurvive realistic setbacks", ha="center", va="center", transform=ax.transAxes, fontsize=11, color="#223e51", bbox={"facecolor": "white", "alpha": 0.94, "edgecolor": "#c4d0d8", "pad": 10})
                    ax.set_title(f"{tech.title()} · {stage_label} (0)", fontsize=11, fontweight="bold", color="#123c5c")

            for c in range(4):
                axes[row_idx, c].set_xlabel("Easting (km)", fontsize=9)
                axes[row_idx, c].tick_params(labelsize=8)

        fig.suptitle(f"{study_cfg['name']} — Before vs. After OpenStreetMap + Realistic Clearances", fontsize=19, fontweight="bold", color="#123c5c", y=0.97)
        fig.legend(
            handles=[
                Patch(color="#c54d4c", label="Excluded (OSM landuse, buildings+setbacks, roads/rail, water, wetlands, forest, Prime Ag/WCO)"),
                Patch(color="#e1a937", label="Sub-threshold sliver (< 5 ha Solar / < 25 ha Wind) — filtered before clustering"),
                Patch(color="#1b8a5a", label="Viable REZ candidate land"),
                Patch(color="#6c7a86", label="HDBSCAN standalone outlier patch"),
            ],
            loc="lower center", bbox_to_anchor=(0.5, 0.03), ncol=2, frameon=False, fontsize=9.5,
        )
        fig.subplots_adjust(left=0.05, right=0.98, top=0.88, bottom=0.14, hspace=0.26, wspace=0.16)
        fig.savefig(run / "Screened Clustering Comparison.png", dpi=150, facecolor=fig.get_facecolor())
        plt.close(fig)


VIEWER_SCRIPT = r"""
const P=__PAYLOAD__;
const viewer=map_rez_screened;
const technology=document.getElementById('technology'), stage=document.getElementById('stage'), groups=document.getElementById('groups');
const geographicFilter=document.getElementById('geographic-filter');
const restrictionControl=document.getElementById('restrictions');
const esc=v=>String(v??'Not reported').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number=(v,d=3)=>Number(v).toLocaleString(undefined,{maximumFractionDigits:d});
const colour=id=>Number(id)===0?'#60707c':P.colors[(Number(id)-1)%P.colors.length];
const active=()=>P.technologies[technology.value];
const model=()=>stage.value==='screening'?'hdbscan':stage.value;
let statusLayer,parentLayer,fragmentLayer,zoneLayer,highlightLayer;
const initial=P.technologies.solar.screening.bounds;
const fullBounds=L.latLngBounds(initial);
viewer.fitBounds(fullBounds,{padding:[16,16]});
L.control.zoom({position:'bottomright'}).addTo(viewer);
viewer.createPane('screening');viewer.getPane('screening').style.zIndex=390;
viewer.createPane('fragments');viewer.getPane('fragments').style.zIndex=410;
viewer.createPane('highlights');viewer.getPane('highlights').style.zIndex=450;
function clear(layer){if(layer)viewer.removeLayer(layer);return null;}
function show(title,body){document.getElementById('selection-title').textContent=title;document.getElementById('selection').innerHTML=body;}
function value(key,v){if(v===null||v===undefined||v==='')return 'Not reported';if(typeof v==='number'){if(key.endsWith('_fraction'))return number(v*100,2)+'%';return number(v,key==='longitude'||key==='latitude'?5:3);}return esc(v);}
function tableOf(obj,keys){const defs=Object.fromEntries(active().table.columns.map(c=>[c.key,c])), fitted=new Set(Object.values(active().table.feature_groups).flat());return '<table>'+keys.filter(k=>k in obj).map(k=>'<tr><td>'+esc(defs[k]?.label||k.replaceAll('_',' '))+(defs[k]?.unit?'<br><span class="muted">'+esc(defs[k].unit)+'</span>':'')+(fitted.has(k)?'<br><span class="muted">Used for feature grouping</span>':'')+'</td><td>'+value(k,obj[k])+'</td></tr>').join('')+'</table>';}
function makeHighlight(feature){highlightLayer=clear(highlightLayer);if(feature)highlightLayer=L.geoJSON(feature,{pane:'highlights',interactive:false,style:{color:'#112f43',weight:3,fillOpacity:0}}).addTo(viewer);}
function showParent(p){groups.value='';makeHighlight(null);show(p.cell_id+' · original 1 km cell','<p>Parent audit cell. Only contiguous patches meeting the utility size threshold enter clustering.</p><table><tr><td>Hard Excluded</td><td>'+number(p.excluded_fraction*100,2)+'%</td></tr><tr><td>Sub-threshold sliver (&lt; min ha)</td><td>'+number(p.uncertain_fraction*100,2)+'%</td></tr><tr><td>Viable REZ Candidate</td><td>'+number(p.potential_fraction*100,2)+'%</td></tr><tr><td>Retained area</td><td>'+number(p.potential_area_km2,4)+' km²</td></tr><tr><td>Retained fragments</td><td>'+number(p.node_count,0)+'</td></tr></table>');}
function showNode(index){const d=active(),r=d.table.rows[index];if(!r)return;const geo=d.clustering.models.geographic?.labels[index], ward=d.clustering.models.two_stage?.labels[index], hdb=d.clustering.models.hdbscan?.labels[index];const hdbTxt=hdb===0?'Standalone Outlier (Unclustered)':'REZ '+hdb;makeHighlight(d.cells.features[index]);let body='<p class="selected-note"><strong>HDBSCAN:</strong> '+esc(hdbTxt)+'<br><strong>Connected Ward:</strong> Group '+esc(ward)+' (Geo '+esc(geo)+')</p><p><strong>'+number(r.area_km2,4)+' km²</strong> ('+number(r.area_km2*100,2)+' ha) retained in '+esc(r.parent_cell_id)+'.</p>';
const keys=['municipality','wind_host_record','wind_mean_mps','solar_ghi_kwh_m2_day','slope_mean_deg','lc_agriculture_fraction','lc_shrub_grass_bare_fraction','lc_developed_fraction','building_footprint_fraction','soil_cli1_dominant_polygon','nearest_osm_substation_km','nearest_osm_power_line_km','nearest_hydro_lines_km','nearest_hydro_sites_km'];body+=tableOf(r,keys)+'<details><summary>All retained attributes</summary>'+tableOf(r,d.table.columns.map(c=>c.key))+'</details>';show(r.cell_id,body);}
function groupSummaries(){return active().clustering.cluster_summaries?.[model()]||[];}
function populateGroups(){let summaries=groupSummaries();if(stage.value==='two_stage'&&geographicFilter.value)summaries=summaries.filter(s=>Number(s.geographic_group_id)===Number(geographicFilter.value));groups.innerHTML='<option value="">Choose a zone / group to zoom & inspect</option>'+summaries.map(s=>'<option value="'+s.cluster_id+'">'+esc(s.zone_label||('Group '+s.cluster_id))+' · '+number(s.area_km2,2)+' km² (~'+number(s.est_capacity_mw,1)+' MW)</option>').join('');groups.disabled=!summaries.length;}
function showGroup(id,zoom=true){const d=active(),s=groupSummaries().find(s=>Number(s.cluster_id)===Number(id));if(!s)return;const f=d.zones.features.find(f=>f.properties.model_id===model()&&Number(f.properties.cluster_id)===Number(id));makeHighlight(f);if(f&&zoom)viewer.fitBounds(L.geoJSON(f).getBounds(),{padding:[35,35],maxZoom:14});let body='<p><i class="swatch" style="background:'+colour(id)+'"></i> <strong>'+number(s.area_km2,3)+' km²</strong> ('+number(s.area_km2*100,1)+' ha) · <strong>~'+number(s.est_capacity_mw,1)+' MW</strong> illustrative nameplate</p><p>'+number(s.n_components,0)+' contiguous patch'+(s.n_components===1?'':'es')+' ('+number(s.node_count,0)+' grid fragments).</p>';
body+=tableOf(s.means||{},['wind_mean_mps','solar_ghi_kwh_m2_day','slope_mean_deg','lc_agriculture_fraction','lc_shrub_grass_bare_fraction','nearest_hydro_lines_km','nearest_hydro_sites_km']);show(s.zone_label||('Group '+id),body);}
function redraw(){const d=active();statusLayer=clear(statusLayer);parentLayer=clear(parentLayer);fragmentLayer=clear(fragmentLayer);zoneLayer=clear(zoneLayer);highlightLayer=clear(highlightLayer);
const isScreen=stage.value==='screening',labels=d.clustering.models[model()]?.labels||[];restrictionControl.disabled=isScreen;
if(isScreen||restrictionControl.checked)statusLayer=L.imageOverlay(d.screening.images[isScreen?'all':'restrictions'],d.screening.bounds,{pane:'screening',opacity:isScreen?.78:.44,interactive:false}).addTo(viewer);
parentLayer=L.geoJSON(d.parents,{style:{color:'#000',weight:0,opacity:0,fillOpacity:0},onEachFeature:(f,l)=>{l.on('click',e=>{L.DomEvent.stopPropagation(e);showParent(f.properties);});}}).addTo(viewer);
fragmentLayer=L.geoJSON(d.cells,{pane:'fragments',style:f=>{const i=d.index[f.properties.cell_id],lbl=labels[i];const isOut=(stage.value==='hdbscan'&&lbl===0);return {color:isScreen?'#155d3e':isOut?'#4e5d68':'#20384c',weight:isScreen?.4:.6,dashArray:isOut?'4,3':null,opacity:.8,fillColor:isScreen?'#1b8a5a':colour(lbl),fillOpacity:isScreen?.25:isOut?.35:.65};},onEachFeature:(f,l)=>{const i=d.index[f.properties.cell_id],r=d.table.rows[i],lbl=labels[i];const tag=stage.value==='hdbscan'?(lbl===0?'Outlier patch':'HDBSCAN REZ '+lbl):('Group '+lbl);l.bindTooltip(esc(r.cell_id)+'<br>'+number(r.area_km2*100,1)+' ha'+(isScreen?'':' · '+esc(tag)),{sticky:true,direction:'top'});l.on('click',e=>{L.DomEvent.stopPropagation(e);showNode(i);});}}).addTo(viewer);
if(!isScreen)zoneLayer=L.geoJSON({type:'FeatureCollection',features:d.zones.features.filter(f=>f.properties.model_id===stage.value)},{pane:'highlights',interactive:false,style:f=>({color:f.properties.cluster_id===0?'#596873':'#163247',weight:f.properties.cluster_id===0?1.1:1.6,dashArray:f.properties.cluster_id===0?'5,4':null,opacity:.9,fill:false})}).addTo(viewer);
const areas=d.table.metadata.screening_area_km2,diag=d.clustering.diagnostics;
const geographicSummaries=d.clustering.cluster_summaries?.geographic||[];geographicFilter.innerHTML='<option value="">All geographic groups</option>'+geographicSummaries.map(s=>'<option value="'+s.cluster_id+'">Geographic group '+s.cluster_id+' · '+number(s.area_km2,2)+' km²</option>').join('');document.getElementById('geographic-filter-control').hidden=stage.value!=='two_stage';populateGroups();document.getElementById('group-control').hidden=isScreen;
let statExtra='';
if(isScreen)statExtra='<p class="muted">Hard excluded: '+number(areas.excluded,2)+' km² · Filtered slivers (&lt; min ha): '+number(areas.uncertain,2)+' km².</p>';
else if(stage.value==='hdbscan')statExtra='<p><strong>'+diag.hdbscan_rez_count+' HDBSCAN REZ zones</strong> + '+diag.hdbscan_outlier_patches+' standalone outlier patches · <strong>~'+number(diag.est_total_capacity_mw,1)+' MW</strong> total candidate potential.</p>';
else statExtra='<p><strong>'+groupSummaries().length+' '+(stage.value==='geographic'?'geographic':'Connected Ward')+' groups</strong> · <strong>~'+number(diag.est_total_capacity_mw,1)+' MW</strong> total candidate potential.</p>';
document.getElementById('model-stats').innerHTML='<div class="metrics"><div class="metric"><strong>'+number(areas.potential,2)+'</strong>viable km²</div><div class="metric"><strong>'+number(diag.connected_component_count,0)+'</strong>clean patches</div></div>'+statExtra;
const captions={screening:'OSM urban/landuse + AAFC developed + realistic building/road/rail clearances + minimum patch size applied.',geographic:'Stage 1: Area-weighted K-means on projected coordinates only.',two_stage:'Connected Spatial Ward: splits/merges strictly within contiguous patches across 5 balanced feature families.',hdbscan:'HDBSCAN (blended distance α=0.35): groups nearby multi-patch pockets with matching attributes into REZ corridors and isolates lone outlier patches.'};
document.getElementById('stage-caption').textContent=captions[stage.value];
document.getElementById('legend-items').innerHTML='<span class="legend-item"><i class="swatch" style="background:#c54d4c"></i>Excluded (OSM + buffers + rules)</span><span class="legend-item"><i class="swatch" style="background:#e1a937"></i>Filtered sliver (&lt; min ha)</span>'+(isScreen?'<span class="legend-item"><i class="swatch" style="background:#1b8a5a"></i>Viable REZ land</span>':stage.value==='hdbscan'?'<span class="legend-item"><i class="swatch" style="background:linear-gradient(90deg,#3275b5,#bd6638,#7752a8)"></i>HDBSCAN REZ Zones</span><span class="legend-item"><i class="swatch" style="background:#60707c"></i>Standalone Outlier Patch</span>':'<span class="legend-item"><i class="swatch" style="background:linear-gradient(90deg,#3275b5,#bd6638,#7752a8)"></i>Cluster Groups</span>');
document.getElementById('technology-files').innerHTML=d.links.map(l=>'<a href="'+esc(l.href)+'">'+esc(l.title)+'</a>').join('');
if(!d.table.rows.length)show('No viable patches ≥ threshold in this window','<div class="empty"><strong>0 patches survive realistic clearances and minimum utility size for '+technology.options[technology.selectedIndex].text+'.</strong><p>Switch to Google Satellite or OpenStreetMap basemap to see why: town settlements, 550 m wind receptor setbacks, lakes, and forest leave no 25+ ha wind block inside this window.</p></div>');
else show('Click any REZ patch or choose a zone above','<p>Switch basemaps (top-right layer icon → <strong>Google Satellite</strong> or <strong>openstreetmap</strong>) to verify that cities, subdivisions, golf courses, parks, houses, and roads are cleanly excluded.</p>');
}
for(const d of Object.values(P.technologies)){d.index=Object.fromEntries(d.table.rows.map((r,i)=>[r.cell_id,i]));}
technology.onchange=redraw;stage.onchange=redraw;restrictionControl.onchange=redraw;geographicFilter.onchange=populateGroups;groups.onchange=()=>{if(groups.value!=='')showGroup(Number(groups.value));};document.getElementById('reset').onclick=()=>viewer.fitBounds(fullBounds,{padding:[16,16]});
viewer.on('baselayerchange',e=>{document.getElementById('google-brand').style.display=e.name==='Google Satellite'?'block':'none';});
redraw();
"""


def build_osm_viewer(run: Path, screening_run: Path) -> Path:
    study_cfg = json.loads((screening_run / "Study Config.json").read_text())
    old_cluster_dir = ROOT / study_cfg["old_clustering_run"]
    old_rel = quote(os.path.relpath(old_cluster_dir / "REZ Screened Clustering.html", run), safe="/")

    technologies = {}
    for tech in ("wind", "solar"):
        folder = run / tech
        table = json.loads((folder / "location_table.json").read_text())
        cells = json.loads((folder / "cells.geojson").read_text())
        clustering = json.loads((folder / "clustering.json").read_text())
        zones = json.loads((folder / "clusters.geojson").read_text())
        rows = table["rows"]
        by_id = {f["properties"]["cell_id"]: f for f in cells["features"]}
        cells["features"] = [by_id[r["cell_id"]] for r in rows]
        links = [
            {"href": f"{tech}/Location%20Clusters.csv", "title": f"{tech.title()} candidate fragments + Ward & HDBSCAN IDs (CSV)"},
            {"href": f"{tech}/Cluster%20Summary.csv", "title": f"{tech.title()} REZ zone summaries & est. MW (CSV)"},
            {"href": f"{tech}/Candidate%20Locations.csv", "title": f"{tech.title()} 55+ attribute table (CSV)"},
        ]
        technologies[tech] = {
            "table": table,
            "cells": cells,
            "clustering": clustering,
            "zones": zones,
            "parents": parent_geojson(table["metadata"], json.loads((folder / "parent_summary.json").read_text())["rows"]),
            "screening": screening_images(folder / "status.tif"),
            "links": links,
        }

    make_before_after_figure(run, screening_run, technologies)

    bounds = study_cfg["bounds"]
    centre_lon, centre_lat = Transformer.from_crs(study_cfg["crs"], 4326, always_xy=True).transform(
        (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
    )
    m = folium.Map(location=[centre_lat, centre_lon], zoom_start=10, tiles=None, prefer_canvas=True, zoom_control=False)
    m._id = "rez_screened"
    m.default_js = []
    m.default_css = []
    figure = m.get_root()
    figure._id = "rez_screened_figure"

    leaflet_css = re.sub(
        r"""url\((["']?)(images/[^)"']+)\1\)""",
        lambda match: "url(" + data_url("assets/vendor/" + match.group(2)) + ")",
        (ROOT / "assets/vendor/leaflet.css").read_text(),
    )
    figure.header.add_child(Element("<style>" + leaflet_css + "</style>"))
    figure.header.add_child(Element("<script>" + (ROOT / "assets/vendor/leaflet.js").read_text().split("//# sourceMappingURL=")[0] + "</script>"))

    for index, base in enumerate(json.loads((ROOT / "data/basemaps.json").read_text())):
        url = base["template"]
        if base.get("provider") == "carto":
            url += "?key=" + carto_browser_key()
        tile = folium.TileLayer(
            tiles=url, name=base["title"], attr=base["credit"],
            max_native_zoom=base.get("maxNativeZoom", 19), max_zoom=19,
            show=bool(base.get("default")), overlay=False,
        )
        tile._id = "screened_base_" + str(index)
        tile.add_to(m)

    control = folium.LayerControl(position="topright", collapsed=True)
    control._id = "screened_basemaps"
    control.add_to(m)
    figure.header.add_child(Element(f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>REZ OSM + HDBSCAN — {escape(study_cfg['name'])}</title><style>{CSS}</style>"))

    rules = study_cfg["osm_rules"]
    html = f"""<header><h1>REZ Screening &amp; Clustering · {escape(study_cfg['name'])}</h1><p>OpenStreetMap land-use + AAFC Developed + Realistic Clearances (Solar {rules['solar_building_clearance_m']:g}m bldg / ≥{rules['min_patch_solar_ha']:g} ha · Wind {rules['wind_building_setback_m']:g}m O. Reg. 359/09 / ≥{rules['min_patch_wind_ha']:g} ha) · Connected Ward vs. HDBSCAN</p></header>
<aside>
<div class="notice"><strong>Urban &amp; backyard fragments eliminated.</strong> Combines OpenStreetMap occupied land use, StatCan 2021 settlements, AAFC 2025 developed cover, ODB+LIO+OSM building clearances, ORN+OSM road/rail ROWs, and utility minimum patch sizes. <a href="{old_rel}">Compare with previous Nov 27 map →</a></div>
<label for="technology">Technology</label>
<select id="technology">
  <option value="solar" selected>Ground-mounted solar (≥ {rules['min_patch_solar_ha']:g} ha, {rules['solar_building_clearance_m']:g} m bldg)</option>
  <option value="wind">Onshore wind (≥ {rules['min_patch_wind_ha']:g} ha, {rules['wind_building_setback_m']:g} m bldg)</option>
</select>
<label for="stage">Clustering / View Stage</label>
<select id="stage">
  <option value="screening">1 · Screening categories (OSM + Clearances)</option>
  <option value="geographic">2 · Geographic groups (Coordinate K-Means)</option>
  <option value="two_stage">3 · Connected Ward (Within-Patch Sub-Zones)</option>
  <option value="hdbscan" selected>4 · HDBSCAN REZ Zones (+ Isolated Outliers)</option>
</select>
<p id="stage-caption" class="muted stage-caption"></p>
<div id="model-stats"></div>
<div id="group-control">
  <div id="geographic-filter-control" hidden>
    <label for="geographic-filter">Filter by geographic group</label>
    <select id="geographic-filter"></select>
  </div>
  <label for="groups">Inspect a Zone / Group</label>
  <select id="groups"></select>
</div>
<label class="checklabel"><input id="restrictions" type="checkbox" checked> Show excluded &amp; filtered-sliver backdrop</label>
<div class="action-row"><button id="reset">Zoom to full study window</button></div>
<h2 id="selection-title">Inspect a location</h2>
<div id="selection"></div>
<h2>Downloads &amp; Before/After Figure</h2>
<div id="technology-files" class="links"></div>
<div class="links"><a href="Screened%20Clustering%20Comparison.png">Open 8-panel Before vs. After + Ward vs. HDBSCAN figure</a></div>
<a class="image-link" href="Screened%20Clustering%20Comparison.png"><img src="Screened%20Clustering%20Comparison.png" alt="Before vs After OSM Screening, Ward, and HDBSCAN"></a>
</aside>
<details id="legend" class="legend" open><summary>Legend · collapse</summary><div id="legend-items" class="legend-items"></div></details>"""

    google_logo = base64.b64encode((ROOT / "assets/vendor/google-maps-logo.png").read_bytes()).decode("ascii")
    html += '<div id="google-brand"><img alt="Google Maps" src="data:image/png;base64,' + google_logo + '"></div>'
    figure.html.add_child(Element(html))

    payload = json.dumps({"technologies": technologies, "colors": COLORS}, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    page = figure.render().replace("</html>", "<script>" + VIEWER_SCRIPT.replace("__PAYLOAD__", payload) + "</script>\n</html>")
    dest = run / "REZ Screened Clustering.html"
    dest.write_text(page, encoding="utf-8")
    return dest


def run_pipeline(screening_run: Path, output_dir: Path, geographic_groups: int = 8) -> dict:
    screening_run = screening_run.resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"Output folder already exists: {output_dir}")
    check_map_unchanged()

    study_cfg_path = screening_run / "Study Config.json"
    builder = ScreenedBuilder(
        output_dir,
        ROOT / "outputs/clustering/2026-11-25-wellington-dufferin-01",
        screening_run=screening_run,
        study_config=study_cfg_path,
    )
    builder.build()

    summary = {}
    for tech in ("wind", "solar"):
        enrich_osm_grid_distances(output_dir / tech, screening_run)
        res = cluster_technology_with_hdbscan(output_dir / tech, groups=geographic_groups)
        summary[tech] = res["diagnostics"]

    viewer_path = build_osm_viewer(output_dir, screening_run)
    after_map = check_map_unchanged()

    run_manifest = {
        "run_id": output_dir.name,
        "created_toronto": datetime.now(ZoneInfo("America/Toronto")).isoformat(),
        "screening_run": str(screening_run.relative_to(ROOT)),
        "viewer": str(viewer_path.relative_to(ROOT)),
        "scoring_enabled": False,
        "ranking_enabled": False,
        "models_included": ["geographic", "two_stage", "hdbscan"],
        "diagnostics": summary,
        "map_protection": after_map,
    }
    write_json(output_dir / "run.json", run_manifest)
    print("Built viewer:", viewer_path, flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return run_manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screening-run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--geographic-groups", type=int, default=8)
    args = parser.parse_args()
    run_pipeline(args.screening_run, args.output, args.geographic_groups)


if __name__ == "__main__":
    main()
