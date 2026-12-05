"""Build a diverse ten-location review sample from an immutable pilot run.

Only the separate review_data.json and figures/ outputs are written. Original
candidate geometry/properties are copied without recomputation or modification.
"""
from __future__ import annotations

import argparse
import atexit
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile

_mpl_cache = tempfile.TemporaryDirectory(prefix="rez-review-matplotlib-")
atexit.register(_mpl_cache.cleanup)
os.environ.setdefault("MPLCONFIGDIR", _mpl_cache.name)
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter, MaxNLocator
import geopandas as gpd
import numpy as np
from pyproj import Transformer
import rasterio
from shapely.geometry import box, mapping, shape
from shapely.ops import transform as transform_geometry

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, owned, read_json, relative, sha256, utc_now, write_json

SOURCE = ROOT / "outputs/screening/2026-11-25-pilot-01"
OUTPUT = ROOT / "outputs/screening/2026-11-25-ten-location-review"

SELECTION = [
    ("WIND-001", "High score", "Highest mean wind score in the pilot; contrasts favourable line proximity with a station distance at the 30 km search cap."),
    ("WIND-020", "Western access contrast", "A western high-scoring example with a much shorter mapped-station distance, adding geographic and access diversity."),
    ("WIND-048", "Middle score / review flags", "Near the middle of the wind ranking, with Crown policy, ANSI and agricultural review flags."),
    ("WIND-081", "Borderline area / existing development", "Qualifying area is close to the 100 ha grouping minimum; nearby existing turbines and generation add a distinct review case."),
    ("WIND-092", "Borderline score", "Lowest mean score among qualifying wind candidates; a northern example with nearby existing development."),
    ("SOLAR-001", "High score", "Highest mean solar score; a small qualifying patch with station distance at the 30 km search cap."),
    ("SOLAR-021", "Middle score / Crown flag", "A middle-to-upper-ranked solar example with a Crown policy flag, adding a land-authority review case."),
    ("SOLAR-029", "Middle score", "The median-ranked solar candidate, with natural-heritage and candidate-agriculture flags."),
    ("SOLAR-052", "Western geographic contrast", "A western solar example far from the main eastern cluster, with a lower qualifying score and a different mapped-access setting."),
    ("SOLAR-057", "Borderline score", "Lowest mean score among qualifying solar candidates; northern location with ANSI, natural-heritage and candidate-agriculture flags."),
]

CONTEXT_LAYERS = ["municipal", "roads", "water", "streams", "wetlands", "buildings", "hydro_lines", "hydro_sites"]
PALETTE = ["#dce1e5", "#7b648f", "#d9eaf3", "#e6a33d"]
INK = "#163e55"
CANDIDATE = "#006b73"


def canonical_sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verify_record(path, expected):
    if not path.is_file():
        raise FileNotFoundError(path)
    actual = sha256(path)
    if actual != expected:
        raise ValueError(f"Source hash mismatch: {relative(path)}")
    return {"path": relative(path), "sha256": actual, "bytes": path.stat().st_size}


def local_subset(frame, bounds):
    if frame.empty:
        return frame
    indices = frame.sindex.query(box(*bounds), predicate="intersects")
    return frame.iloc[indices]


def layer_plot(ax, frame, bounds, **style):
    selected = local_subset(frame, bounds)
    if not selected.empty:
        selected.plot(ax=ax, **style)


def extent_for(geometry, technology):
    west, south, east, north = geometry.bounds
    margin = 650 if technology == "solar" else 900
    span = max(east - west, north - south) + margin * 2
    span = max(span, 2400 if technology == "solar" else 6000)
    x, y = (west + east) / 2, (south + north) / 2
    return [x - span / 2, y - span / 2, x + span / 2, y + span / 2]


def add_scale(ax, bounds):
    west, south, east, north = bounds
    span = east - west
    choices = [100, 200, 500, 1000, 2000, 5000]
    length = max(v for v in choices if v <= span * .27)
    x, y = west + span * .065, south + span * .08
    height = span * .012
    ax.plot([x, x + length], [y, y], color=INK, linewidth=3, zorder=20)
    for px in [x, x + length]:
        ax.plot([px, px], [y - height, y + height], color=INK, linewidth=1.2, zorder=20)
    ax.text(x + length / 2, y + span * .028, f"{length:,} m", ha="center", fontsize=10.5, color=INK,
            bbox={"facecolor": "white", "edgecolor": "none", "alpha": .9, "pad": 1.5}, zorder=21)


def format_axis(ax, bounds):
    west, south, east, north = bounds
    ax.set_xlim(west, east)
    ax.set_ylim(south, north)
    ax.set_aspect("equal")
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x / 1000:.1f}"))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda y, _: f"{y / 1000:.1f}"))
    ax.xaxis.set_major_locator(MaxNLocator(3))
    ax.yaxis.set_major_locator(MaxNLocator(3))
    ax.tick_params(labelsize=9.5)
    ax.set_xlabel("UTM easting (km)", fontsize=10.5)
    ax.set_ylabel("UTM northing (km)", fontsize=10.5)
    for spine in ax.spines.values():
        spine.set_color("#a9bbc6")
    ax.annotate("Grid N", xy=(.94, .93), xytext=(.94, .78), xycoords="axes fraction",
                ha="center", va="center", fontsize=9.5, color=INK,
                arrowprops={"arrowstyle": "-|>", "color": INK, "linewidth": 1.2},
                bbox={"facecolor": "white", "edgecolor": "none", "alpha": .85, "pad": 1.3}, zorder=25)
    add_scale(ax, bounds)


def candidate_outline(ax, geometry, crs, fill=False):
    frame = gpd.GeoSeries([geometry], crs=crs)
    if fill:
        frame.plot(ax=ax, facecolor="#a6d7d1", alpha=.25, edgecolor="none", zorder=7)
    frame.boundary.plot(ax=ax, color="white", linewidth=2.6, zorder=18)
    frame.boundary.plot(ax=ax, color=CANDIDATE, linewidth=1.25, zorder=19)


def figure_for(location, geometry, vectors, status, crs, filename):
    bounds = extent_for(geometry, location["technology"])
    west, south, east, north = bounds
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 7.35))
    fig.subplots_adjust(left=.07, right=.98, top=.80, bottom=.30, wspace=.25)
    short_band = location['selection_band'].split(' / ')[0]
    fig.suptitle(f"{location['review_order']:02d}  {location['candidate_id']}  ·  {short_band}",
                 fontsize=17, fontweight="bold", color=INK, y=.975)
    municipality = ", ".join(location["municipal_names"])
    fig.text(.5, .927, municipality, ha="center", fontsize=12, color=INK)
    fig.text(.5, .885, f"Mean score {location['mean_score']:.2f} / 100   |   Qualifying area {location['qualifying_area_ha']:,.2f} ha   |   Provisional", ha="center", fontsize=12, color="#526a7b")

    values, transform = status
    cmap = ListedColormap(PALETTE)
    cmap.set_bad("white")
    height, width = values.shape
    x0, y0 = transform * (0, 0)
    x1, y1 = transform * (width, height)
    axes[0].imshow(values, extent=[x0, x1, y1, y0], origin="upper", cmap=cmap,
                   norm=BoundaryNorm([-.5, .5, 1.5, 2.5, 3.5], 4), interpolation="nearest", zorder=0)
    candidate_outline(axes[0], geometry, crs)
    axes[0].set_title("Screening outcome", fontsize=13, color=INK, pad=10)

    ax = axes[1]
    ax.set_facecolor("#f7f9fa")
    layer_plot(ax, vectors["wetlands"], bounds, facecolor="#c0dca7", edgecolor="#83a86b", linewidth=.3, zorder=1)
    layer_plot(ax, vectors["water"], bounds, facecolor="#a5d2ec", edgecolor="#5a9fc5", linewidth=.45, zorder=2)
    layer_plot(ax, vectors["streams"], bounds, color="#7eb8d8", linewidth=.45, zorder=3)
    layer_plot(ax, vectors["buildings"], bounds, facecolor="#59646c", edgecolor="none", zorder=5)
    layer_plot(ax, vectors["roads"], bounds, color="#b18b57", linewidth=.7, zorder=4)
    layer_plot(ax, vectors["hydro_lines"], bounds, color="#7e4aa0", linewidth=1.2, zorder=6)
    layer_plot(ax, vectors["hydro_sites"], bounds, color="#593275", marker="s", markersize=25, zorder=12)
    candidate_outline(ax, geometry, crs, fill=True)
    ax.set_title("Public physical context", fontsize=13, color=INK, pad=10)
    for ax in axes:
        format_axis(ax, bounds)
    left_legend = [Patch(facecolor=c, edgecolor="none", label=l) for c, l in zip(PALETTE,
                   ["Excluded by trial rules", "Required input unknown", "Below score threshold", "Above threshold cells"])]
    left_legend.append(Line2D([0], [0], color=CANDIDATE, linewidth=2, label="Selected candidate boundary"))
    axes[0].legend(handles=left_legend, loc="upper left", bbox_to_anchor=(-.04, -.18), frameon=False,
                   fontsize=10.5, ncol=1, handlelength=1.4, borderaxespad=0, labelspacing=.35)
    right_legend = [Patch(facecolor="#a5d2ec", label="Water / streams"), Patch(facecolor="#c0dca7", label="Wetlands"),
                    Patch(facecolor="#59646c", label="Mapped buildings"), Line2D([0], [0], color="#b18b57", linewidth=1.4, label="Roads"),
                    Line2D([0], [0], color="#7e4aa0", linewidth=1.8, label="Mapped power lines"),
                    Line2D([0], [0], color="#593275", marker="s", linestyle="none", markersize=5, label="Mapped electrical stations")]
    axes[1].legend(handles=right_legend, loc="upper left", bbox_to_anchor=(-.04, -.18), frameon=False,
                   fontsize=10.5, ncol=2, handlelength=1.3, borderaxespad=0, labelspacing=.45, columnspacing=.8)
    fig.text(.5, .025, "100 m screening grid · NAD83 / UTM 17N · White = outside the pilot · Boundaries are search areas, not parcels or approvals",
             ha="center", fontsize=10, color="#526a7b")
    fig.savefig(filename, dpi=150, facecolor="white")
    plt.close(fig)
    return bounds


def overview(locations, geometries, vectors, statuses, report, filename):
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 7.9))
    fig.subplots_adjust(left=.07, right=.98, top=.83, bottom=.18, wspace=.26)
    cmap = ListedColormap(PALETTE)
    cmap.set_bad("white")
    bounds = report["grid"]["bounds"]
    crs = report["grid"]["crs"]
    to_metric = Transformer.from_crs(4326, crs, always_xy=True).transform
    for ax, technology in zip(axes, ["wind", "solar"]):
        values, transform = statuses[technology]
        x0, y0 = transform * (0, 0)
        x1, y1 = transform * (values.shape[1], values.shape[0])
        ax.imshow(values, extent=[x0, x1, y1, y0], cmap=cmap, norm=BoundaryNorm([-.5, .5, 1.5, 2.5, 3.5], 4), interpolation="nearest")
        for location in [l for l in locations if l["technology"] == technology]:
            g = geometries[location["candidate_id"]]
            candidate_outline(ax, g, crs)
            x, y = to_metric(location["representative_longitude"], location["representative_latitude"])
            ax.scatter([x], [y], s=30, facecolor=INK, edgecolor="white", linewidth=.6, zorder=22)
            ax.annotate(str(location["review_order"]), (x, y), xytext=(6, 6), textcoords="offset points",
                        fontsize=11, fontweight="bold", color=INK, bbox={"facecolor":"white","edgecolor":"none","alpha":.9,"pad":1.5},zorder=23)
        ax.set_title(f"{technology.title()} · 5 review examples", fontsize=14, color=INK, pad=10)
        format_axis(ax, bounds)
    fig.suptitle("Ten locations selected for review", fontsize=18, color=INK, fontweight="bold", y=.965)
    fig.text(.5, .912, "High, middle and borderline examples with geographic and review-flag diversity", ha="center", fontsize=12, color=INK)
    legend = [Patch(facecolor=c, edgecolor="none", label=l) for c, l in zip(PALETTE,
              ["Excluded", "Input unknown", "Below threshold", "Above threshold"])]
    legend.append(Line2D([0], [0], color=CANDIDATE, linewidth=2, label="Selected candidate"))
    fig.legend(handles=legend, loc="lower center", bbox_to_anchor=(.5, .085),
               ncol=5, frameon=False, fontsize=10, handlelength=1.4, columnspacing=1.6)
    fig.text(.5, .045, "Numbers refer to review order, not ranking. This sample is not the ten best sites. All results remain provisional.", ha="center", fontsize=11, color="#526a7b")
    fig.savefig(filename, dpi=150, facecolor="white")
    plt.close(fig)


def proximity(value, label):
    capped = value >= 30000 - .01
    return {"value_m_as_recorded": value, "search_cap_m": 30000,
            "comparison": "at_least" if capped else "approximately",
            "display": "≥ 30 km (search cap)" if capped else (f"{value / 1000:,.2f} km" if value >= 1000 else f"{value:,.1f} m"),
            "label": label,
            "interpretation": "Minimum stored distance over the candidate's qualifying cell centres; not distance from the inspection coordinate and not connection capability."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    source, output = args.source_run.resolve(), args.output.resolve()
    if source == output or not output.is_relative_to((ROOT / "outputs/screening").resolve()):
        raise ValueError("Review output must be separate and under outputs/screening")
    checksums = read_json(source / "checksums.json")
    verified = [verify_record(source / name, expected) for name, expected in checksums.items()]
    source_before = {name: sha256(source / name) for name in checksums}
    report = read_json(source / "run.json")
    preparation = read_json(source / "source_preparation.json")
    source_records = {}
    for kind in ["vectors", "rasters"]:
        source_records.update(read_json(source / f"source_manifest_{kind}.json")["layers"])
    vectors = {}
    prepared_verified = []
    for layer in CONTEXT_LAYERS:
        record = preparation["layers"][layer]
        if record.get("status") != "ok":
            raise ValueError(f"Prepared context unavailable: {layer}")
        path = owned(record["path"])
        prepared_verified.append(verify_record(path, record["sha256"]))
        frame = gpd.read_file(path)
        if frame.crs != report["grid"]["crs"]:
            raise ValueError(f"Prepared CRS mismatch: {layer}")
        vectors[layer] = frame
    by_id = {}
    statuses = {}
    for technology in ["wind", "solar"]:
        for feature in read_json(source / f"{technology}_candidates.geojson")["features"]:
            by_id[feature["properties"]["candidate_id"]] = feature
        with rasterio.open(source / f"{technology}_status.tif") as dataset:
            if dataset.crs != report["grid"]["crs"]:
                raise ValueError("Status raster CRS mismatch")
            statuses[technology] = dataset.read(1), dataset.transform
    points = read_json(source / "wind_trial_positions.geojson")["features"]
    output.mkdir(parents=True, exist_ok=True)
    figures = output / "figures"
    figures.mkdir(exist_ok=True)
    to_metric = Transformer.from_crs(4326, report["grid"]["crs"], always_xy=True).transform
    geometries = {}
    locations = []
    for order, (candidate_id, band, reason) in enumerate(SELECTION, 1):
        feature = by_id[candidate_id]
        location = deepcopy(feature["properties"])
        geometry = transform_geometry(to_metric, shape(feature["geometry"]))
        geometries[candidate_id] = geometry
        municipal = local_subset(vectors["municipal"], geometry.bounds)
        municipal = municipal[municipal.geometry.intersection(geometry).area > .01]
        source_ids = sorted(set(CONTEXT_LAYERS + [location["technology"], "slope", "crop_cover", "agricultural_land_base", "specialty_crops", "protected"] +
                                [f for f in location["review_flags"] if f in source_records]))
        location.update({
            "review_order": order, "selection_band": band, "selection_reason": reason,
            "municipal_names": sorted(municipal["MUNICIPAL_NAME"].dropna().astype(str).unique().tolist()),
            "upper_tier_names": sorted(municipal["UPPER_TIER_MUNICIPALITY"].dropna().astype(str).unique().tolist()),
            "geometry": deepcopy(feature["geometry"]), "original_feature_sha256": canonical_sha(feature),
            "source_feature_file": relative(source / f"{location['technology']}_candidates.geojson"),
            "figure": f"figures/{candidate_id}.png", "source_references": source_ids,
            "proximity_display": {"line": proximity(location["nearest_mapped_line_m"], "Nearest mapped line"),
                                  "station": proximity(location["nearest_mapped_station_m"], "Nearest mapped electrical station")},
            "wind_trial_points": [deepcopy(f) for f in points if f["properties"]["candidate_id"] == candidate_id],
            "geometry_note": "Exact original candidate geometry and metrics retained. Coordinates, flags and scores describe a provisional search area, not a parcel, approval or engineered layout.",
        })
        bounds = figure_for(location, geometry, vectors, statuses[location["technology"]], report["grid"]["crs"], output / location["figure"])
        location["figure_extent"] = {"crs": report["grid"]["crs"], "bounds": bounds}
        location["figure_sha256"] = sha256(output / location["figure"])
        # Confirm every original metric/property and geometry survived unchanged.
        assert all(location[k] == v for k, v in feature["properties"].items())
        assert location["geometry"] == feature["geometry"]
        locations.append(location)
        print(candidate_id, location["municipal_names"], location["figure"], flush=True)
    overview_path = figures / "review-overview.png"
    overview(locations, geometries, vectors, statuses, report, overview_path)
    relevant_ids = sorted({key for loc in locations for key in loc["source_references"]})
    sources = {key: {"title": source_records[key].get("title", key.replace("_", " ").title()),
                     "source_url": source_records[key].get("source_url"),
                     "source_reference": source_records[key].get("source_reference"),
                     "license": source_records[key].get("license"), "retrieved_utc": source_records[key].get("retrieved_utc"),
                     "scope": source_records[key].get("scope"), "limitations": source_records[key].get("limitations", [])}
               for key in relevant_ids}
    unchanged = all(sha256(source / name) == digest for name, digest in source_before.items())
    if not unchanged:
        raise ValueError("Immutable pilot source files changed during review preparation")
    result = {"schema_version": 1, "created_utc": utc_now(),
              "status": "review_sample_of_provisional_candidates_not_site_validation",
              "source_run": {"path": relative(source), "run_json": relative(source / "run.json"),
                             "sha256": sha256(source / "run.json"), "checksums_sha256": sha256(source / "checksums.json"),
                             "source_files_unchanged": unchanged},
              "selection_method": "Purposive review sample: five wind and five solar candidates across high, middle and borderline qualifying cases, with geographic and mapped-flag diversity. IDs and individual rationales are fixed in the generator. This is not a top-ten list or statistically representative sample.",
              "distance_interpretation": "Original pilot distances are capped at 30,000 m. Values at that cap are reported as at least 30 km, not an exact nearest-feature measurement. Distances are candidate-wide minima over qualifying cell centres.",
              "wind_interpretation": "Trial positions are illustrative within each 5 km window; windows are alternatives. Cross-window spacing and engineering feasibility are not established.",
              "source_files": verified, "prepared_context_files": prepared_verified,
              "sources": sources, "locations": locations,
              "overview": {"figure": "figures/review-overview.png", "sha256": sha256(overview_path)},
              "generator": {"path": relative(Path(__file__)), "sha256": sha256(Path(__file__))}}
    write_json(output / "review_data.json", result)
    print("Review data:", output / "review_data.json", flush=True)


if __name__ == "__main__":
    main()
