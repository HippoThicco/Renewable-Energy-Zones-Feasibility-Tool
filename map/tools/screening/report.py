"""Human-readable, offline pilot report and reproducible static figures."""
from __future__ import annotations

import base64
import html
import os
from pathlib import Path

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap, BoundaryNorm
from matplotlib.patches import Patch
import numpy as np
from pyproj import Transformer

from common import DATA, ROOT, owned, read_json


def escape(value):
    return html.escape(str(value))


def table(headers, rows):
    return '<div class="table-scroll"><table><thead><tr>' + ''.join(f'<th>{escape(x)}</th>' for x in headers) + '</tr></thead><tbody>' + ''.join(
        '<tr>' + ''.join(f'<td>{escape(x)}</td>' for x in row) + '</tr>' for row in rows) + '</tbody></table></div>'


def make_figures(output, report, results, prepared):
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.titleweight": "bold"})
    palette = ["#dce1e5", "#655879", "#dcecf4", "#e6a33d"]
    cmap = ListedColormap(palette)
    cmap.set_bad("white")
    norm = BoundaryNorm([-.5, .5, 1.5, 2.5, 3.5], 4)
    west, south, east, north = report["grid"]["bounds"]
    extent = [west / 1000, east / 1000, south / 1000, north / 1000]
    project = Transformer.from_crs(4326, report["grid"]["crs"], always_xy=True)
    fig, axes = plt.subplots(1, 2, figsize=(13.4, 8.5), constrained_layout=True)
    for ax, technology in zip(axes, ["wind", "solar"]):
        ax.imshow(results[technology]["status"], cmap=cmap, norm=norm, extent=extent, interpolation="nearest")
        label_positions = []
        for feature in results[technology]["features"][:10]:
            props = feature["properties"]
            x, y = project.transform(props["representative_longitude"], props["representative_latitude"])
            ax.plot(x / 1000, y / 1000, "o", color="#123c5c", markersize=6)
            anchor = (x / 1000, y / 1000)
            offsets = [(1.2, 1.2), (-2, 1.2), (1.2, -1.8), (-2, -1.8), (3.5, 2.8), (-4, 2.8), (3.5, -3), (-4, -3)]
            for dx, dy in offsets:
                label = (anchor[0] + dx, anchor[1] + dy)
                if (extent[0] + 1 < label[0] < extent[1] - 1 and extent[2] + 1 < label[1] < extent[3] - 1
                        and all(abs(label[0] - a) > 2 or abs(label[1] - b) > 1.6 for a, b in label_positions)):
                    break
            label_positions.append(label)
            ax.annotate(str(props["rank"]), anchor, xytext=label, textcoords="data",
                        fontsize=8, color="#123c5c", fontweight="bold",
                        arrowprops={"arrowstyle": "-", "color": "#123c5c", "linewidth": .6},
                        bbox={"facecolor": "white", "alpha": .8, "edgecolor": "none", "pad": .6})
        ax.set_title(f"{technology.title()} | trial score ≥ {report['scenarios'][technology]['score_threshold']:g}", color="#123c5c", pad=12)
        ax.set_xlabel("Easting (km, NAD83 / UTM 17N)")
        ax.set_ylabel("Northing (km)")
        ax.ticklabel_format(useOffset=False)
        ax.set_aspect("equal")
        for spine in ax.spines.values():
            spine.set_color("#b7c5ce")
    fig.suptitle("Wellington–Dufferin pilot\nProvisional screening results — no approved or confirmed viable sites", fontsize=17, color="#123c5c")
    legend = [Patch(facecolor=color, label=label) for color, label in zip(palette,
              ["Excluded by trial rules", "Required data unknown", "Below score threshold", "Above threshold, before grouping"])]
    fig.legend(handles=legend, loc="outside lower center", ncol=2, frameon=False)
    fig.savefig(output / "pilot-screening.png", dpi=170, facecolor="white")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 4.8), constrained_layout=True)
    for technology, color in [("wind", "#176b8b"), ("solar", "#b26d15")]:
        trials = [x for x in report["sensitivity"] if x["technology"] == technology and x["trial"].startswith("score_")]
        trials.sort(key=lambda x: float(x["trial"].split("_")[1]))
        ax.plot([float(x["trial"].split("_")[1]) for x in trials], [x["above_threshold_ha"] / 100 for x in trials],
                marker="o", linewidth=2, color=color, label=technology.title())
    ax.set_xlabel("Trial score threshold")
    ax.set_ylabel("Qualifying cell area (km²), before grouping")
    ax.set_title("Sensitivity to the score threshold", color="#123c5c")
    ax.set_xticks([60, 70, 80])
    ax.grid(axis="y", color="#e1e7eb")
    ax.legend(frameon=False)
    fig.savefig(output / "threshold-sensitivity.png", dpi=160, facecolor="white")
    plt.close(fig)


def image_data(path):
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def make_report(output, report, results, prepared):
    make_figures(output, report, results, prepared)
    rules = read_json(owned(report["rules"]))
    wind, solar = rules["scenarios"]["wind"], rules["scenarios"]["solar"]
    shared = rules["exclusions"]["shared"]
    source_names = {x["id"]: x["title"] for x in read_json(ROOT / "data" / "catalogue.json")["layers"]}
    source_records = {}
    for name in ["rasters", "vectors"]:
        source_records.update(read_json(DATA / "manifests" / f"{name}.json")["layers"])
    counts = report["scenarios"]
    summary_rows = []
    for technology in ["wind", "solar"]:
        item = counts[technology]
        summary_rows.append([technology.title(), f'{item["pilot_ha"] / 100:,.1f}',
                             f'{item["excluded_union_ha"] / 100:,.1f}',
                             f'{item["unknown_not_excluded_ha"] / 100:,.1f}',
                             f'{item["above_score_threshold_ha"] / 100:,.1f}', item["candidate_count"],
                             f'{item["candidate_area_ha"] / 100:,.1f}'])
    weight_rows = [[name.title()] + [f'{rules["scenarios"][technology]["weights"][name] * 100:g}%' for technology in ["wind", "solar"]]
                   for name in ["resource", "grid", "terrain", "roads", "landcover"]]
    sections = []
    flag_labels = {"ansi": "Natural/scientific interest", "natural_heritage": "Natural heritage system", "crown": "Crown policy review",
                   "reserve": "Reserve land authority", "soil_cli": "Agricultural soil review", "prime_agriculture_review": "Prime agriculture review",
                   "candidate_agriculture_review": "Candidate agriculture review", "existing_turbines_nearby": "Existing turbines nearby",
                   "existing_generation_nearby": "Existing generation nearby"}
    for technology in ["wind", "solar"]:
        values = counts[technology]["top_candidates"]
        rows = [[x["candidate_id"], f'{x["mean_score"]:.1f}', f'{x["qualifying_area_ha"]:,.0f}',
                 f'{x["resource_mean"]:.2f}', f'{x["representative_latitude"]:.5f}, {x["representative_longitude"]:.5f}',
                 ", ".join(flag_labels.get(flag, flag.replace('_', ' ')) for flag in x["review_flags"]) or "No listed polygon flag; universal gaps still apply"] for x in values]
        sections.append(f'<h2>{technology.title()} candidate search areas</h2><p>All entries are provisional. Resource units: {escape(rules["scenarios"][technology]["resource"]["units"])}.</p>' +
                        (table(["ID", "Mean score / 100", "Qualifying ha", "Mean resource", "Sample latitude, longitude", "Additional mapped flags"], rows) if rows else '<p>No areas met the grouping criteria in this trial.</p>') +
                        f'<p><a href="{technology}_candidates.csv">Candidate table (CSV)</a> · <a href="{technology}_candidates.geojson">Candidate polygons (GeoJSON)</a></p>')
    source_rows = []
    for layer in source_names:
        record = source_records.get(layer, {})
        prepared_record = prepared["layers"].get(layer, {})
        count = prepared_record.get("feature_count")
        coverage = prepared_record.get("coverage_fraction")
        source_rows.append([source_names[layer], "Prepared" if prepared_record.get("status") == "ok" else "Unavailable",
                            f'{coverage:.1%} raster coverage' if coverage is not None else f'{count:,} halo features' if count is not None else "Unavailable",
                            record.get("scope", "See manifest"), record.get("license", record.get("licence", "Unverified"))])
    sensitivity_rows = [[x["technology"].title(), x["trial"].replace('_', ' ').capitalize(), f'{x["above_threshold_ha"] / 100:,.2f}',
                         f'{x["overlap_with_baseline_jaccard"]:.1%}' if x["overlap_with_baseline_jaccard"] is not None else "No qualifying cells",
                         f'{x["new_ha"] / 100:,.2f}', f'{x["lost_ha"] / 100:,.2f}'] for x in report["sensitivity"]]
    checked = sum(len(x) for x in report["validation"].values())
    docs = lambda name: escape(os.path.relpath(ROOT / "docs" / "screening" / name, output))
    content = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>REZ public-data screening pilot — provisional results</title><style>
body{{font:16px/1.55 system-ui,-apple-system,Segoe UI,sans-serif;color:#243e50;background:#f3f6f8;margin:0}}main{{max-width:1180px;margin:24px auto;background:white;padding:32px 40px;border-radius:12px}}h1{{font-size:30px;line-height:1.2;margin:8px 0 14px;color:#123c5c}}h2{{font-size:23px;margin-top:32px;color:#123c5c}}h3{{font-size:18px}}.eyebrow{{font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:#52758b}}.notice{{border-left:5px solid #d69225;background:#fff6df;padding:18px 22px;margin:22px 0}}.notice p{{margin:4px 0}}table{{border-collapse:collapse;width:100%;font-size:14px}}th{{text-align:left;background:#edf3f6;color:#123c5c}}th,td{{padding:10px 12px;border-bottom:1px solid #dce5eb;vertical-align:top}}.table-scroll{{overflow-x:auto}}img{{width:100%;height:auto;border:1px solid #dce5eb;border-radius:6px}}a{{color:#006d94}}.small{{font-size:13px;color:#5c7181}}li{{margin:7px 0}}code{{font-size:13px;overflow-wrap:anywhere}}@media(max-width:700px){{main{{margin:0;padding:20px 16px;border-radius:0}}h1{{font-size:26px}}}}
</style></head><body><main>
<div class="eyebrow">Ontario REZ · Public-data research pilot · 25 November 2026</div>
<h1>Local data, screening rules and first pilot results</h1>
<p>Study area: {escape(report["pilot"]["name"])}. Only the portions inside the specified geographic rectangle are analysed. The existing Ontario REZ Screening Map remains unchanged.</p>
<div class="notice"><strong>These are provisional search areas, not confirmed viable or approved sites.</strong><p>Current agricultural designations, complete receptors/habitat, land rights, engagement and electrical connection capability remain unverified. The score is a relative preference index, not probability, MW capacity or project economics.</p></div>
<h2>What the trial found</h2>
{table(["Technology", "Pilot km²", "Excluded km²", "Unknown km²¹", "Above threshold km²²", "Candidate areas", "Grouped km²"], summary_rows)}
<p class="small">¹ Missing computational data outside excluded cells. Even when this is zero, current legal/field completeness is not established. ² Before the area/spacing grouping test. Pilot/excluded/unknown/threshold totals count whole analysis cells; grouped areas use geometry clipped to the exact study boundary. Individual exclusion areas overlap; the union is counted once.</p>
<img alt="Wind and solar trial screening maps showing excluded, unknown and above-threshold cells" src="{image_data(output / 'pilot-screening.png')}">
<p>Numbered points identify the ten highest-ranked candidate search areas for each technology. Solar uses connected qualifying areas of at least {solar['min_patch_ha']:g} ha. Wind groups qualifying land in fixed {wind.get('search_window_m',5000)/1000:g} km search windows, requires at least {wind['min_patch_ha']:g} ha in total and {wind['min_turbine_positions']} trial positions at least {wind['turbine_spacing_m']:g} m apart, and preserves unsuitable gaps. The wind windows are alternatives; their trial position counts must not be added into a capacity estimate.</p>
{''.join(sections)}
<h2>Draft rules used in this run</h2>
{table(["Score component", "Wind weight", "Solar weight"], weight_rows)}
<ul><li>Wind resource score spans {wind['resource']['min']:g}–{wind['resource']['max']:g} m/s at 100 m. Solar spans {solar['resource']['min']:g}–{solar['resource']['max']:g} kWh/m²/day of horizontal irradiation. Scores clamp to 0–100 outside these endpoints; the endpoints are study choices.</li>
<li>Terrain score declines from {wind['slope']['best_deg']:g}° to {wind['slope']['max_deg']:g}° for wind and {solar['slope']['best_deg']:g}° to {solar['slope']['max_deg']:g}° for solar; steeper cells are excluded in this trial. The maximum native slope within each analysis cell is used.</li>
<li>Grid access is one distance score using the nearer mapped line/station. Wind/solar favourable distances are {wind['grid_distance']['best_m']/1000:g}/{solar['grid_distance']['best_m']/1000:g} km, reaching zero at {wind['grid_distance']['max_m']/1000:g}/{solar['grid_distance']['max_m']/1000:g} km. Road favourable distances are {wind['road_distance']['best_m']:g}/{solar['road_distance']['best_m']:g} m, reaching zero at {wind['road_distance']['max_m']/1000:g}/{solar['road_distance']['max_m']/1000:g} km. Neither demonstrates technical access.</li>
<li>Conservative footprint exclusions cover water, wetlands, protected/conserved land, buildings, built-up land and mapped airport areas. Watercourses/water use {shared['streams_buffer_m']:g}/{shared['water_buffer_m']:g} m proxy buffers; roads use a {shared['roads_buffer_m']:g} m buffer from their centreline. Wind applies a {rules['exclusions']['wind']['buildings_buffer_m']:g} m buffer to all mapped buildings as an intentionally broad receptor proxy.</li>
<li>Specialty-crop polygons are excluded for both technologies; historic prime-agricultural polygons additionally exclude solar. The 2018 GGH agricultural source and separate public specialty-crop snapshot are research proxies, not current official-plan confirmation.</li>
<li>Numeric crop classes for water, wetland/peatland and occupied cover also exclude land. Separate maximum-resampled masks retain any such native pixel, and any unknown pixel, within a coarser analysis cell. Modal land-cover classes supply preference scores only. Cloud, zero and unlisted classes remain unknown.</li>
<li>Every numerical buffer and weighting is a draft assumption, not a universal regulatory setback. Exclusions always override the weighted score. Municipal, Indigenous, Crown and approval issues remain separate flags.</li></ul>
<p><a href="{docs('Screening Matrix.md')}">Full 24-layer matrix and assumptions</a> · <a href="{docs('Data Gaps.md')}">Data gaps and public policy references</a></p>
<h2>How sensitive are the results?</h2>
<img alt="Qualifying area versus trial score threshold for wind and solar" src="{image_data(output / 'threshold-sensitivity.png')}">
{table(["Technology", "Trial", "Above threshold km²", "Overlap with baseline³", "New km²", "Lost km²"], sensitivity_rows)}
<p class="small">³ Intersection divided by union of qualifying cells. Sensitivity figures precede area/spacing grouping. Smaller buffer tests explore model dependence and do not establish that smaller setbacks are permissible. Grid resolution, wind window alignment, source uncertainty and engineering layouts require further validation.</p>
<h2>Public data library</h2>
<p>Original downloads and service responses are retained with source URLs, dates, licences and SHA-256 hashes. Separate prepared copies use NAD83 / UTM zone 17N and a 100 m analysis grid. Resampling does not improve original resolution: wind is approximately 250 m, solar approximately 10 km, and crop/elevation approximately 30 m. Some datasets are province-wide; detailed vectors and terrain are limited to the pilot and surrounding area.</p>
{table(["Layer", "Preparation", "Pilot / halo check", "Downloaded scope", "Licence"], source_rows)}
<h2>Verification and unresolved work</h2>
<p>All {checked} output candidates passed exclusion-overlap, known-data, score-threshold and geometry checks. This is computational validation; it does not replace field or engineering verification.</p>
<ul>{''.join(f'<li>{escape(x)}</li>' for x in report['critical_gaps'])}</ul>
<p>The source layer may omit real features even when a download and its coverage checks pass. No site is promoted to a confirmed green/viable status by this run.</p>
<p><a href="run.json">Complete run record</a> · <a href="sensitivity.csv">Sensitivity table</a> · <a href="checksums.json">Output checksums</a></p>
<p class="small">Existing map integrity: {report['map']['file_count']} original files unchanged. HTML SHA-256 <code>{report['map']['html_sha256']}</code>. Report generated from saved local data; no external scripts, basemaps or browser API keys are embedded.</p>
</main></body></html>'''
    (output / "Pilot Screening Report.html").write_text(content, encoding="utf-8")
