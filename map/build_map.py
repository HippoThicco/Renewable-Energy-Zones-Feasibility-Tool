#!/usr/bin/env python3
"""Build the local, single-file Ontario REZ Screening Map."""
import argparse
import base64
import hashlib
from collections import Counter
from html import escape
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import re
from urllib.parse import quote

import folium
from branca.element import Figure, Template
from folium.map import CustomPane

from tools.map_branding import branding_tokens
from tools.category_styles import configure_public_categories

ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "outputs" / "Ontario REZ Screening Map.html"


def text(path):
    return (ROOT / path).read_text(encoding="utf-8")


def data_url(path):
    return "data:image/png;base64," + base64.b64encode((ROOT / path).read_bytes()).decode()


def attach_municipal_listings(collection, report):
    direct = {}
    upper = set()
    for row in report["entries"]:
        match = row.get("official_boundary_match")
        if match is None:
            continue
        if match["tier"] == "Upper Tier Municipality":
            upper.add(match["name"])
        else:
            direct.setdefault(str(match["id"]), []).append(str(row["number"]))
    for feature in collection["features"]:
        props = feature["properties"]
        records = direct.get(str(props["MUNID"]))
        props["WCO_CATEGORY"] = "listed" if records else "not_listed"
        props["WCO_LISTING"] = (
            "Listed unwilling · September 2025 · item " + ", ".join(records)
            if records else "No direct listing · September 2025"
        )
        if props.get("UPPER_TIER_MUNICIPALITY") in upper:
            props["WCO_UPPER_TIER"] = "Listed separately by WCO · September 2025"


def attach_turbine_classes(collection, report):
    categories = {"I", "II", "III", "S", "Unverified"}
    for feature in collection["features"]:
        props = feature["properties"]
        rating = report["models"].get(props.get("model"), {})
        category = rating.get("class", "Unverified")
        if category not in categories:
            raise ValueError("Unknown IEC turbine class in the model lookup.")
        props["iec_class"] = category
        props["iec_label"] = "IEC class unverified" if category == "Unverified" else "IEC Class " + category
        props["iec_designation"] = rating.get("designation", "Unverified")
        props["iec_basis"] = rating.get("basis", "No unambiguous model specification verified.")
        if source_id := rating.get("source"):
            props["iec_source"] = report["sources"][source_id]["url"]


def carto_browser_key():
    key = os.environ.get("REZ_CARTO_KEY")
    if key is None:
        config = Path(os.environ.get("REZ_CARTO_KEY_FILE") or ROOT / "assets" / "carto_basemaps.json")
        if not config.is_file():
            raise ValueError("Configure a CARTO browser key in assets/carto_basemaps.json or REZ_CARTO_KEY.")
        key = json.loads(config.read_text(encoding="utf-8-sig")).get("api_key")
    if not isinstance(key, str) or not key or any(character.isspace() for character in key):
        raise ValueError("The configured CARTO browser key is invalid.")
    return quote(key, safe="")


def catalogue():
    data = json.loads(text("data/catalogue.json"))
    data["basemaps"] = json.loads(text("data/basemaps.json"))
    carto_key = carto_browser_key()
    for base in data["basemaps"]:
        base["type"] = "tile"
        if base.get("provider") == "carto":
            template = base["template"]
            if not template.startswith("https://basemaps.cartocdn.com/") or "?" in template or "#" in template:
                raise ValueError("CARTO browser keys can only be attached to CARTO tile URLs.")
            base["template"] = template + "?key=" + carto_key
            del base["provider"]
    del data["basemap"]  # The original basemap remains in the live-source verification input.
    subjects = [data["focus"], *data["basemaps"], *data["layers"], *data["references"]]
    legend_sources = json.loads(text("data/provenance/live_legends.json"))["layers"]
    live_checks = json.loads(text("data/provenance/live_checks.json"))["checks"]
    category_styles = json.loads(text("data/public_sources/public-layer-categories.json"))["layers"]
    ids = [entry["id"] for entry in subjects]
    if len(ids) != len(set(ids)):
        raise ValueError("Source IDs must be unique.")
    for entry in subjects:
        configure_public_categories(entry, category_styles)
        if entry["id"] == "white":
            continue
        if not entry["source"].startswith("https://") or not entry.get("publisher"):
            raise ValueError(f"{entry['id']} requires a public source and publisher.")
        if entry["type"] == "geojson":
            entry["geojson"] = json.loads(text(entry.pop("file")))
            if not entry["geojson"].get("features"):
                raise ValueError(f"{entry['id']} snapshot is empty.")
            if host_list := entry.pop("hostList", None):
                attach_municipal_listings(entry["geojson"], json.loads(text(host_list)))
            if iec_file := entry.pop("iecClasses", None):
                attach_turbine_classes(entry["geojson"], json.loads(text(iec_file)))
        elif entry["type"] == "raster":
            metadata = json.loads(text(entry.pop("metadata")))
            entry["image"] = data_url(entry.pop("file"))
            west, south, east, north = metadata["display_bounds_epsg4326"]
            entry["bounds"] = [[south, west], [north, east]]
            if value_file := entry.pop("inspectionFile", None):
                entry["inspectionImage"] = data_url(value_file)
                entry["inspectionBounds"] = metadata["display_bounds_epsg3857"]
        layer_legend = {} if entry.get("context") or entry.get("dynamicLayers") else legend_sources.get(entry["id"], {})
        for field in ("legend", "ramp"):
            if field in layer_legend:
                entry[field] = layer_legend[field]
        if entry["type"] == "geojson" and entry.get("classField"):
            counts = Counter(feature["properties"].get(entry["classField"]) for feature in entry["geojson"]["features"])
            known = {part["value"] for part in entry["legend"]}
            other_count = sum(count for value, count in counts.items() if value not in known)
            if other_count:
                entry["legend"].append({"shape": entry["legend"][0].get("shape"), "color": "#7f8c8d",
                                        "label": "Other / unspecified", "value": None, "default": True})
            for part in entry["legend"]:
                count = other_count if part.get("default") else counts[part["value"]]
                part["label"] += " (" + str(count) + ")"
        if entry["id"] in live_checks and entry["type"] in {"arcgis", "imageServer", "wms", "tile"}:
            check = live_checks[entry["id"]]
            if check["passed"]:
                entry["check"] = "A representative Ontario request returned a valid, nonblank map image."
            else:
                entry["check"] = "The last service probe could not verify a representative map image."
        ramp = entry.get("ramp")
        if ramp and ramp.get("file"):
            ramp["image"] = data_url(ramp.pop("file"))
        for item in entry.get("legend", []):
            if item.get("file"):
                item["image"] = data_url(item.pop("file"))
    current_siting = ROOT / "data/screening/config/current_siting_run.json"
    if current_siting.exists():
        current = json.loads(current_siting.read_text(encoding="utf-8"))
        bundle_path = (ROOT / current["map_bundle"]).resolve()
        if not bundle_path.is_relative_to(ROOT) or not bundle_path.is_file():
            raise ValueError("The current siting bundle must belong to this map project.")
        raw = bundle_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != current["map_bundle_sha256"]:
            raise ValueError("The current siting bundle changed after verification.")
        bundle = json.loads(raw)
        data["sitingBundle"] = bundle
        results = []
        for technology in ("wind", "solar"):
            counts = bundle["cellCounts"][technology]
            legend = [{"label": bundle["statusLabels"][str(code)],
                       "color": "#" + "".join(f"{x:02x}" for x in bundle["colors"][str(code)][:3])}
                      for code in (1, 2, 3)]
            results.append({
                "id": "siting_" + technology, "title": technology.title() + " siting results",
                "type": "siting", "siting": technology, "group": "Ontario siting results",
                "pane": "siting", "default": technology == "wind", "opacity": 1,
                "publisher": "Derived locally from public Statistics Canada, Ontario and federal inputs",
                "source": "https://open.canada.ca/data/en/dataset/edf21f3a-33c2-4602-9694-d6e1361692a9",
                "license": "Source-specific public-data licences; see run manifest",
                "credit": "Public-data Ontario siting screen · Statistics Canada · Geospatial Ontario · AAFC · NRCan",
                "vintage": "Run 25 November 2026; source dates vary", "scale": "250 m regional analysis; no parcel clearance",
                "note": " ".join(bundle["notes"]), "legend": legend,
                "legendNote": "250 m cells · General Ontario profile · " +
                    ("No green cells: required checks remain unresolved. " if not counts["3"] else "") +
                    "Click a location for reasons. No scores.",
                "check": f"{counts['1']:,} excluded; {counts['2']:,} uncertain; {counts['3']:,} potentially buildable cells.",
                "relatedSources": bundle.get("sourceRecords") or [{"title": "AAFC annual crop inventory", "url": "https://open.canada.ca/data/en/dataset/89073037-d2fc-4a6d-9ce9-f0b1bcb48745"}],
            })
        data["layers"] = results + data["layers"]
        data["groups"].insert(0, {"title": "Ontario siting results", "open": True})
    return data


def attach(parent, child, name):
    # Folium normally generates random names. Stable names make local builds comparable.
    child._id = name
    return child.add_to(parent)


def folium_map(data):
    figure = Figure()
    figure._template = Template(text("src/map.html"))
    map_view = folium.Map(
        location=[50, -85], zoom_start=5, tiles=None, min_zoom=3, max_zoom=17,
        zoom_control=False, prefer_canvas=True,
    )
    map_view.default_js = []
    map_view.default_css = []
    map_view.options.update(
        maxBounds=[[39, -105], [60, -65]], maxBoundsViscosity=0.65, zoomSnap=0.5, zoomDelta=0.5,
    )
    attach(figure, map_view, "rez")
    for pane, rank in {
        "resource": 320, "screen": 350, "siting": 360,
        "labels": 365, "planning-agriculture": 372, "planning-municipal": 376,
        "boundaries": 380, "grid": 410, "locations": 430,
    }.items():
        attach(map_view, CustomPane(pane, z_index=rank, pointer_events=pane in {"grid", "locations"}),
               pane.replace("-", "_"))

    if sum(bool(base.get("default")) for base in data["basemaps"]) != 1:
        raise ValueError("Select one default basemap.")
    bases = {}
    for base in data["basemaps"]:
        base_id = base["id"]
        title = base["title"]
        native_zoom = base.get("maxNativeZoom", 17)
        tile = folium.TileLayer(
            tiles=base["template"], name=title, attr=base["credit"],
            max_native_zoom=native_zoom, max_zoom=17, no_wrap=True,
            show=base.get("default", False) and not base.get("provider"),
        )
        if base.get("provider"):
            group = attach(map_view, folium.FeatureGroup(name=title, overlay=False, show=base.get("default", False)), base_id)
            tile.control = False
            attach(group, tile, base_id)
        elif base.get("labelTemplate"):
            group = attach(map_view, folium.FeatureGroup(name=title, overlay=False, show=base.get("default", False)), base_id)
            tile.show = True
            tile.control = False
            attach(group, tile, base_id)
            attach(group, folium.TileLayer(
                tiles=base["labelTemplate"], attr=base["credit"], max_native_zoom=native_zoom, max_zoom=17,
                overlay=True, control=False, no_wrap=True, pane="labels",
            ), base_id + "_labels")
        else:
            group = attach(map_view, tile, base_id)
        bases[base_id] = (group, tile)

    overlays = {}
    for entry in data["layers"]:
        layer_id = entry["id"]
        label = '<span class="rez-layer-name" data-layer="' + escape(layer_id) + '"><span>' + escape(entry["title"]) + '</span></span>'
        group = folium.FeatureGroup(name=label, show=entry.get("default", False))
        overlays[layer_id] = attach(map_view, group, layer_id)

    control = attach(map_view, folium.LayerControl(position="topright", collapsed=False), "rez")
    bindings = [
        "const map = " + map_view.get_name() + ";",
        "const layerControl = " + control.get_name() + ";",
        "const layerGroups = {" + ", ".join(f"{json.dumps(key)}: {group.get_name()}" for key, group in overlays.items()) + "};",
        "const baseLayers = {" + ", ".join(
            f"{json.dumps(key)}: {{group: {group.get_name()}, tile: {tile.get_name()}}}"
            for key, (group, tile) in bases.items()
        ) + "};",
    ]
    return figure, "\n".join(bindings)


def build(output):
    data = catalogue()
    figure, bindings = folium_map(data)
    leaflet_css = re.sub(
        r"""url\((["']?)(images/[^)"']+)\1\)""",
        lambda match: "url(" + data_url("assets/vendor/" + match.group(2)) + ")",
        text("assets/vendor/leaflet.css"),
    )
    tokens = {
        "LEAFLET_CSS": leaflet_css,
        "MAP_CSS": text("src/map.css"),
        "CATALOGUE": json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
        "BINDINGS": bindings,
        "LEAFLET_JS": text("assets/vendor/leaflet.js").split("//# sourceMappingURL=", 1)[0],
        "MAP_JS": text("src/map.js"),
        "SITING_RESULTS_JS": text("src/siting_results.js"),
        "LAYER_PANEL_JS": text("src/layer_panel.js"),
        "COORDINATE_SEARCH_JS": text("src/coordinate_search.js"),
        "INSPECT_MAP_JS": text("src/inspect_map.js"),
        "CONTEXT_LAYERS_JS": text("src/context_layers.js"),
        "INSPECT_LAYERS_JS": text("src/inspect_layers.js"),
        "BASEMAP_JS": text("src/basemaps.js"),
        "GOOGLE_MAPS_LOGO": data_url("assets/vendor/google-maps-logo.png"),
    }
    tokens.update({key.strip("@"): value for key, value in branding_tokens().items()})
    page = re.sub(r"@@([A-Z_]+)@@", lambda match: tokens[match.group(1)], figure.render())
    output.parent.mkdir(parents=True, exist_ok=True)
    mode = output.stat().st_mode & 0o777 if output.exists() else 0o644
    with NamedTemporaryFile(dir=output.parent, suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(page.encode("utf-8"))
            stream.close()
            temporary.chmod(mode)
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(build(args.output.resolve()))
