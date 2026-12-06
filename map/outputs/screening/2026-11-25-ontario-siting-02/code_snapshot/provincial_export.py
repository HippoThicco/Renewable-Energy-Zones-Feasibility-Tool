"""Export categorical provincial siting results for the self-contained Folium map.

The analysis GeoTIFFs retain the 250 m equal-area grid. Display tiles are
nearest-neighbour Web Mercator samples; they never interpolate class numbers.
Each PNG stores a 24-bit profile ID, not a score or RGB photograph.
"""
from __future__ import annotations

import argparse
import base64
import html
import io
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, read_json, relative, sha256, write_json
from provincial_run import DEFAULT_RUN, COLORS, LABELS

WORLD_HALF = 20037508.342789244
SIZE = 256


def encode_profiles(values):
    values = np.asarray(values)
    if values.dtype.kind not in "ui" or (values.size and (int(values.min()) < 0 or int(values.max()) >= 2**24)):
        raise ValueError("Profile IDs must be unsigned 24-bit integers")
    rgba = np.empty((*values.shape, 4), "uint8")
    rgba[..., 0] = values >> 16
    rgba[..., 1] = (values >> 8) & 255
    rgba[..., 2] = values & 255
    rgba[..., 3] = np.where(values > 0, 255, 0)
    stream = io.BytesIO()
    Image.fromarray(rgba).save(stream, format="PNG", optimize=True)
    return base64.b64encode(stream.getvalue()).decode("ascii")


def tile_extent(bounds, zoom):
    tile_span = 2 * WORLD_HALF / (2**zoom)
    left, bottom, right, top = bounds
    maximum = 2**zoom - 1
    x0 = max(0, math.floor((left + WORLD_HALF) / tile_span))
    x1 = min(maximum, math.floor((right + WORLD_HALF) / tile_span))
    y0 = max(0, math.floor((WORLD_HALF - top) / tile_span))
    y1 = min(maximum, math.floor((WORLD_HALF - bottom) / tile_span))
    return x0, y0, x1, y1, tile_span


def export_tiles(path, minimum=3, maximum=9):
    result = {}
    with rasterio.open(path) as source:
        bounds = transform_bounds(source.crs, "EPSG:3857", *source.bounds, densify_pts=41)
        wgs84 = transform_bounds(source.crs, "EPSG:4326", *source.bounds, densify_pts=41)
        for zoom in range(minimum, maximum + 1):
            x0, y0, x1, y1, span = tile_extent(bounds, zoom)
            transform = from_origin(-WORLD_HALF + x0 * span, WORLD_HALF - y0 * span,
                                    span / SIZE, span / SIZE)
            with WarpedVRT(source, crs="EPSG:3857", transform=transform,
                           width=(x1 - x0 + 1) * SIZE, height=(y1 - y0 + 1) * SIZE,
                           resampling=Resampling.nearest, nodata=0,
                           warp_mem_limit=128) as warped:
                for y in range(y0, y1 + 1):
                    for x in range(x0, x1 + 1):
                        window = Window((x - x0) * SIZE, (y - y0) * SIZE, SIZE, SIZE)
                        values = warped.read(1, window=window)
                        result[f"{zoom}/{x}/{y}"] = encode_profiles(values)
            print(path.stem, "zoom", zoom, "tiles", (x1 - x0 + 1) * (y1 - y0 + 1), flush=True)
    return result, list(wgs84)


def preview(output, run):
    original_cache = os.environ.get("MPLCONFIGDIR")
    with TemporaryDirectory(prefix="rez-siting-fonts-") as cache:
        if original_cache is None:
            os.environ["MPLCONFIGDIR"] = cache
        try:
            _preview(output, run)
        finally:
            if original_cache is None:
                os.environ.pop("MPLCONFIGDIR", None)


def _preview(output, run):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap, BoundaryNorm
    from matplotlib.patches import Patch
    colors = [[value / 255 for value in COLORS[key]] for key in range(4)]
    cmap = ListedColormap(colors)
    norm = BoundaryNorm([-0.5, 0.5, 1.5, 2.5, 3.5], cmap.N)
    fig, axes = plt.subplots(1, 2, figsize=(12, 8), facecolor="#f4f7fa")
    for ax, technology in zip(axes, ("wind", "solar")):
        with rasterio.open(output / (technology + "_status.tif")) as data:
            factor = max(data.width, data.height) / 1700
            values = data.read(1, out_shape=(round(data.height / factor), round(data.width / factor)),
                               resampling=Resampling.nearest)
        ax.imshow(values, cmap=cmap, norm=norm, interpolation="nearest")
        ax.set_axis_off()
        counts = run["cell_counts"][technology]
        total = sum(counts.values())
        ax.set_title(technology.title() + " siting\n" +
                     " · ".join(f"{LABELS[s]} {counts[str(s)] / total:.1%}" for s in LABELS), fontsize=11, color="#143d55")
    fig.suptitle("Ontario land siting — general Ontario profile", fontsize=19, color="#143d55", y=.95)
    fig.legend(handles=[Patch(facecolor=colors[s], label=LABELS[s]) for s in LABELS],
               loc="lower center", ncol=3, bbox_to_anchor=(.5, .09), frameon=False)
    footer = ("250 m regional cells · No scores · Green: no mapped regional conflict\n"
              "Site verification, current planning, receptors, aviation, tenure and approvals remain to be checked."
              if run.get("assessment_level") == "regional_preliminary" else
              "250 m regional cells · No scores · Green requires resolved mapped checks\n"
              "Unresolved designations, municipal evidence, receptors, aviation and other required checks remain uncertain.")
    fig.text(.5, .055, footer,
             ha="center", fontsize=9, color="#425d70")
    fig.subplots_adjust(top=.86, bottom=.17, left=.025, right=.975, wspace=.025)
    fig.savefig(output / "Ontario Siting Overview.png", dpi=160, facecolor=fig.get_facecolor())
    plt.close(fig)


def report(output, run, bundle):
    if run.get("assessment_level") == "regional_preliminary":
        return regional_report(output, run, bundle)
    rows = []
    for technology in ("wind", "solar"):
        counts = run["cell_counts"][technology]
        total = sum(counts.values())
        for status in LABELS:
            count = counts[str(status)]
            color = "#" + "".join(f"{x:02x}" for x in COLORS[status][:3])
            rows.append(f'<tr><td>{technology.title()}</td><td><span class="key" style="background:{color}"></span>{LABELS[status]}</td><td>{count:,}</td><td>{count / total:.2%}</td></tr>')
    notes = "".join("<li>" + html.escape(note) + "</li>" for note in bundle["notes"])
    sources = "".join('<li><a href="' + html.escape(v["source_url"], quote=True) + '">' + html.escape(k.replace("_", " ")) + '</a> — ' + html.escape(v.get("scope") or "See source manifest") + '</li>'
                      for k, v in run["vector_masks"]["layers"].items() if v.get("status") == "ok")
    page = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Ontario siting results — wind and solar</title><style>
body{margin:0;background:#edf2f6;color:#203a4d;font:16px/1.6 system-ui,sans-serif}main{max-width:1050px;margin:24px auto;padding:28px;background:white;border-top:6px solid #153c55}h1{font-size:28px}a{color:#00658e}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:9px;border-bottom:1px solid #d6e0e7}th{background:#edf2f6}.key{display:inline-block;width:12px;height:12px;margin-right:8px}img{max-width:100%}.notice{background:#fff2d3;border-left:4px solid #bc810f;padding:12px 18px}li{margin:8px 0}code{font-size:13px;overflow-wrap:anywhere}@media(max-width:650px){main{margin:0;padding:16px}td,th{padding:5px;font-size:13px}}</style><main>
<p>Public data · 25 November 2026 · No scoring or ranking</p><h1>Ontario wind and solar siting results</h1>
<p><a href="../../Ontario%20REZ%20Screening%20Map.html">Open the updated map</a> · <a href="../2026-11-25-siting-matrix/Ontario%20Siting%20Matrix.html">Read the matrix</a></p>
<div class="notice"><strong>This is a province-wide evidence screen, not confirmed buildable land.</strong> The first run has no green cells because required legal/design evidence is unresolved. Red identifies mapped physical conflicts; amber preserves everything that still requires review.</div>
<p>In the map, use <strong>Siting → Wind or Solar</strong>, or open <strong>Layers → Ontario siting results</strong>. Click a location for its status and reasons. The bottom legend can be collapsed. Results are bundled locally; the basemap still needs internet access.</p>
<img src="Ontario%20Siting%20Overview.png" alt="Wind and solar provincial categorical screening overview">
<table><thead><tr><th>Technology</th><th>Result</th><th>250 m cells</th><th>Share of cells</th></tr></thead><tbody>''' + "".join(rows) + '''</tbody></table>
<p>Percentages describe touched analysis cells, including partial shoreline cells. They are not surveyed land-area or project-approval statistics.</p><h2>How to interpret the colours</h2><ul>''' + notes + '''</ul>
<h2>Public inputs and remaining coverage</h2><p>The new detailed Ontario boundary includes unorganized territory. Built-up areas and buildings were downloaded across the provincial source layers. Older regional water, wetlands, roads and other extracts retain their limited footprint; their absence elsewhere is never clearance. The retained AAFC crop source stops near 51.15° N. Current designation, municipal resolution, receptor, property/ROW, ecology/hazard, aviation and jurisdiction checks are unresolved.</p>
<p>WCO’s September 2025 list remains a dated wind review flag. A verified current, technology-specific municipal no-go will exclude its adopted area when admitted; the compilation alone is not promoted into legal evidence. Airport footprints do not imply an invented blanket setback. Specialty crops and prime agricultural land remain conditional under the general Ontario profile; LT2 procurement conditions were not silently applied.</p>
<details><summary>Analytical source records</summary><ul>''' + sources + '''</ul></details>
<h2>Audit and reuse</h2><p><a href="run.json">Run manifest</a> · <a href="matrix_applied.json">Exact applied matrix</a> · <a href="display_export.json">Display export receipt</a></p>
<p>The wind/solar status and reason GeoTIFFs retain the complete 250 m analysis. The map uses categorical nearest-neighbour display tiles through zoom 9, then enlarges those pixels; zooming further adds no spatial precision. Existing map basemaps, historical scored pilot outputs and review notes are preserved.</p></main></html>'''
    (output / "Ontario Siting Results.html").write_text(page, encoding="utf-8")


def regional_report(output, run, bundle):
    rows = []
    for technology in ("wind", "solar"):
        counts = run["cell_counts"][technology]
        total = sum(counts.values())
        for code in LABELS:
            color = "#" + "".join(f"{n:02x}" for n in COLORS[code][:3])
            rows.append(f'<tr><td>{technology.title()}</td><td><span class="key" style="background:{color}"></span>{LABELS[code]}</td><td>{counts[str(code)]:,}</td><td>{counts[str(code)] / total:.2%}</td></tr>')
    notes = "".join("<li>" + html.escape(note) + "</li>" for note in bundle["notes"])
    diligence = "".join("<li>" + html.escape(note) + "</li>" for note in bundle["dueDiligence"]["wind"])
    sources = "".join('<li><a href="' + html.escape(item["url"], quote=True) + '">' + html.escape(item["title"]) + '</a></li>' for item in bundle["sourceRecords"])
    page = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Ontario regional siting results — wind and solar</title><style>
body{margin:0;background:#edf2f6;color:#203a4d;font:16px/1.6 system-ui,sans-serif}main{max-width:1050px;margin:24px auto;padding:28px;background:white;border-top:6px solid #153c55}h1{font-size:28px}a{color:#00658e}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:9px;border-bottom:1px solid #d6e0e7}th{background:#edf2f6}.key{display:inline-block;width:12px;height:12px;margin-right:8px}img{max-width:100%}.notice{background:#e7f3eb;border-left:4px solid #23915f;padding:12px 18px}li{margin:8px 0}code{font-size:13px;overflow-wrap:anywhere}@media(max-width:650px){main{margin:0;padding:16px}td,th{padding:5px;font-size:13px}}</style><main>
<p>Public data · 25 November 2026 · Regional candidate screen · No scores</p><h1>Ontario wind and solar siting results</h1>
<p><a href="../../Ontario%20REZ%20Screening%20Map.html">Open the updated map</a> · <a href="../2026-11-25-siting-matrix/Ontario%20Siting%20Matrix.html">Read the matrix</a></p>
<div class="notice"><strong>Green identifies candidates for closer investigation.</strong> It means the declared regional inventories were evaluated and no mapped exclusion or unresolved local review trigger was found. It does not establish legal clearance, municipal consent, available land or project approval.</div>
<p>Use <strong>Siting → Wind or Solar</strong> in the map. Click an area for its reasons, public sources and the site checks that remain. The legend can be collapsed.</p>
<img src="Ontario%20Siting%20Overview.png" alt="Separate wind and solar regional screening results">
<table><thead><tr><th>Technology</th><th>Result</th><th>250 m cells</th><th>Share of cells</th></tr></thead><tbody>''' + "".join(rows) + '''</tbody></table>
<p>These are conservative screening-cell totals, not surveyed land area or usable project hectares. A red footprint-intersecting cell may contain recoverable land outside the feature at a finer scale.</p>
<h2>What changed</h2><ul><li>The directly listed red municipalities are now excluded in full for wind under the user's adopted study policy. The September 2025 wind-only compilation is not transferred to solar or presented as a current legal ruling.</li>
<li>Dense built-up polygons veto every intersecting candidate cell. Actual road-crossing cells are excluded conservatively; ferry and virtual network elements are filtered out. No legal road width or access-cost penalty is invented.</li>
<li>Full published water, wetland, protected and road inventories replace limited regional extracts. A national land-cover source fills northern gaps. Building-symbol records and the three Ontario ODB packages improve footprint and receptor-proxy evidence.</li>
<li>Unresolved project approvals no longer colour the whole province amber. Missing regional data and known local review triggers still do; remaining project checks stay visible on every candidate.</li></ul>
<h2>Interpretation</h2><ul>''' + notes + '''</ul><h2>Site checks that remain</h2><ul>''' + diligence + '''</ul>
<p>Public inventories vary in age and completeness. Neither a download nor an empty area proves the absence of buildings, wetlands, hazards or restrictions. Ordinary forest and crop cover are context; they do not establish significant woodland or current agricultural planning designations. The general Ontario result does not determine LT2 procurement eligibility.</p>
<details><summary>Public analytical sources</summary><ul>''' + sources + '''</ul></details>
<p><a href="run.json">Run manifest</a> · <a href="matrix_applied.json">Applied matrix</a> · <a href="regional_sources_applied.json">Regional source preparation</a> · <a href="landcover_applied.json">Land-cover evidence</a> · <a href="independent_verification.json">Independent verification</a></p>
<p>Analysis uses a 250 m equal-area grid. The map displays nearest-neighbour categorical tiles through zoom 9 and enlarges those pixels at closer zooms. Extra zoom does not add parcel precision. Existing basemaps and source overlays remain available.</p></main></html>'''
    (output / "Ontario Siting Results.html").write_text(page, encoding="utf-8")


def export(output=DEFAULT_RUN):
    output = Path(output).resolve()
    run = read_json(output / "run.json")
    spec = read_json(output / "matrix_applied.json")
    tiles = {}
    for technology in ("wind", "solar"):
        source = output / (technology + "_profiles.tif")
        if sha256(source) != run["files"][source.name]:
            raise ValueError("Analysis raster changed after run completion")
        tiles[technology], bounds = export_tiles(source)
    bundle = {"schemaVersion": 1, "minZoom": 3, "maxNativeZoom": 9, "tileSize": 256,
              "bounds": bounds, "tiles": tiles, "profiles": run["profiles"],
              "reasonCatalog": run["reason_catalog"], "sources": spec["sources"],
              "colors": COLORS, "statusLabels": LABELS, "cellCounts": run["cell_counts"],
              "runId": run["run_id"], "matrixVersion": run["matrix_version"],
              "agriculturalProfile": run["agricultural_profile"], "resolutionMetres": 250, "cellSizeM": 250,
              "notes": [*run["interpretation"],
                        "No green cells in this run: current designation, municipal, receptor, aviation and other required checks remain unresolved.",
                        "Provincial source queries are complete for built-up areas and buildings; source survey completeness and currency still limit the evidence.",
                        "Retained AAFC land-cover data stops near 51.15° N. Regional source extracts do not establish province-wide absence.",
                        "Map pixels are nearest-neighbour display samples of the 250 m analysis. Zooming in does not create parcel precision."]}
    # Add the retained compilation's explicit vintage to display provenance;
    # municipal geometry retrieval is not a council-decision or list date.
    for technology in ("wind", "solar"):
        bundle["reasonCatalog"][technology]["wco_direct_listing"]["evidence"].update(
            publication_month="2025-09",
            note="Secondary wind-host compilation. Geometry retrieval dates are not current council decision dates.")
    bundle["displayProvenanceEnrichment"] = {
        "wcoPublicationMonth": "2025-09",
        "source": "data/public_sources/wco-september-2025.json",
        "sha256": sha256(ROOT / "data/public_sources/wco-september-2025.json"),
        "classificationChanged": False}
    if run.get("assessment_level") == "regional_preliminary":
        bundle["assessmentLevel"] = "regional_preliminary"
        bundle["dueDiligence"] = {t: run["classification_metadata"][t]["due_diligence"] for t in ("wind", "solar")}
        bundle["notes"] = [*run["interpretation"],
            "Public source coverage is not real-world completeness or legal clearance. Source dates and limitations remain attached to the evidence.",
            "Map pixels are nearest-neighbour display samples of 250 m analysis cells; additional zoom does not add parcel precision."]
        bundle["sourceRecords"] = run["source_catalogue"]
    write_json(output / "map_bundle.json", bundle)
    preview(output, run)
    report(output, run, bundle)
    write_json(output / "display_export.json", {
        "run_id": run["run_id"], "run_sha256": sha256(output / "run.json"),
        "resampling": "nearest categorical samples; no continuous interpolation",
        "profile_encoding": "24-bit RGB integer; alpha zero means outside analysis domain",
        "tile_count": {k: len(v) for k, v in tiles.items()}, "bounds_wgs84": bounds,
        "files": {name: sha256(output / name) for name in
                  ("map_bundle.json", "Ontario Siting Overview.png", "Ontario Siting Results.html")}})
    print("Display bundle ready:", relative(output / "map_bundle.json"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=DEFAULT_RUN)
    export(parser.parse_args().run)
