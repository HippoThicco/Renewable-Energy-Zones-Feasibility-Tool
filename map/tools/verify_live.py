#!/usr/bin/env python3
"""Probe live public map layers and cache their publisher-provided legends."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

from PIL import Image
from category_styles import configure_public_categories

ROOT = Path(__file__).resolve().parents[1]
PROVENANCE = ROOT / "data" / "provenance"
LEGENDS = ROOT / "assets" / "legends"
WMS = {"wms": "http://www.opengis.net/wms", "xlink": "http://www.w3.org/1999/xlink"}
FULL_LEGENDS = {"protected", "soil_cli", "crop_cover"}
LIVE_TYPES = {"tile", "arcgis", "imageServer", "wms"}


def request_url(base, params):
    return base + "?" + urlencode(params)


def retrieve(url, directory, name, method="GET"):
    path = directory / name
    request_url = url
    request_options = []
    if method == "POST":
        parsed = urlsplit(url)
        request_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
        request_options = ["--data-binary", parsed.query,
                           "--header", "Content-Type: application/x-www-form-urlencoded"]
    curl = subprocess.run(
        ["/usr/bin/curl", "--silent", "--show-error", "--location",
         "--proto", "=https", "--proto-redir", "=https",
         "--connect-timeout", "12", "--max-time", "28", "--retry", "1",
         "--header", "Origin: null", "--output", str(path),
         "--write-out", "%{http_code}\n%{content_type}\n%{url_effective}", *request_options, request_url],
        check=False, capture_output=True, text=True,
    )
    status, content_type, effective_url = (curl.stdout.splitlines() + ["", "", ""])[:3]
    payload = path.read_bytes() if path.is_file() else b""
    record = {
        "url": url,
        "method": method,
        "effective_url": effective_url,
        "http_status": int(status or 0),
        "content_type": content_type,
        "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    if curl.returncode:
        record["error"] = curl.stderr.strip()
    return payload, record


def mercator(lon, lat):
    radius = 6378137
    return radius * math.radians(lon), radius * math.asinh(math.tan(math.radians(lat)))


def sample_extent(entry):
    west, south, east, north = entry["sample"]
    left, bottom = mercator(west, south)
    right, top = mercator(east, north)
    span_x, span_y = right - left, top - bottom
    scale = 512 / max(span_x, span_y)
    size = (max(1, round(span_x * scale)), max(1, round(span_y * scale)))
    return ",".join(f"{v:.3f}" for v in (left, bottom, right, top)), size


def tile_url(template, sample):
    lon, lat, zoom = sample
    tile_count = 2 ** zoom
    x = math.floor((lon + 180) / 360 * tile_count)
    y = math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * tile_count)
    return template.format(z=zoom, x=x, y=y)


def layer_url(entry):
    kind = entry["type"]
    if kind == "tile":
        return tile_url(entry["template"], entry["sample"])

    bbox, (width, height) = sample_extent(entry)
    if kind == "wms":
        return request_url(entry["service"], {
            "service": "WMS", "version": "1.3.0", "request": "GetMap",
            "layers": entry["layerName"], "styles": entry["styleName"], "crs": "EPSG:3857",
            "bbox": bbox, "width": width, "height": height, "format": "image/png", "transparent": "true",
        })

    params = {
        "bbox": bbox, "bboxSR": 3857, "imageSR": 3857, "size": f"{width},{height}",
        "format": "png32", "transparent": "true", "f": "image",
    }
    if kind == "arcgis":
        params["layers"] = "show:" + ",".join(str(i) for i in entry["sublayers"])
        if entry.get("dynamicLayers"):
            params["dynamicLayers"] = json.dumps(entry["dynamicLayers"], separators=(",", ":"))
        if "where" in entry:
            params["layerDefs"] = json.dumps(entry["where"], separators=(",", ":"))
    if "renderingRule" in entry:
        params["renderingRule"] = json.dumps(entry["renderingRule"], separators=(",", ":"))
    operation = "/exportImage" if kind == "imageServer" else "/export"
    return request_url(entry["service"] + operation, params)


def inspect_image(payload, record):
    if record["http_status"] != 200 or not record["content_type"].startswith("image/"):
        record.setdefault("error", payload[:300].decode("utf-8", errors="replace"))
        return
    try:
        with Image.open(BytesIO(payload)) as source:
            rgba = source.convert("RGBA")
        colours = rgba.getcolors(rgba.width * rgba.height)
        visible = [(count, rgba_value) for count, rgba_value in colours if rgba_value[3]]
        record["dimensions"] = [rgba.width, rgba.height]
        record["nontransparent_pixels"] = sum(count for count, _ in visible)
        record["distinct_visible_rgba_colors"] = len(visible)
        record["passed"] = bool(visible)
    except (OSError, ValueError) as exc:
        record["error"] = str(exc)


def probe(entry, directory):
    method = "POST" if entry.get("dynamicLayers") else "GET"
    payload, record = retrieve(layer_url(entry), directory, "probe-" + entry["id"], method)
    record["id"] = entry["id"]
    record["sample"] = entry["sample"]
    record["passed"] = False
    inspect_image(payload, record)
    return record


def arcgis_legend_url(entry):
    params = {"f": "json"}
    if entry.get("dynamicLayers"):
        params["dynamicLayers"] = json.dumps(entry["dynamicLayers"], separators=(",", ":"))
    if "renderingRule" in entry:
        params["renderingRule"] = json.dumps(entry["renderingRule"], separators=(",", ":"))
    return request_url(entry["service"] + "/legend", params)


def save_png(payload, name):
    with Image.open(BytesIO(payload)) as source:
        rgba = source.convert("RGBA")
    if rgba.getchannel("A").getbbox() is None:
        return None
    path = LEGENDS / (name + ".png")
    rgba.save(path)
    return path.relative_to(ROOT).as_posix()


def arcgis_legend(entry, payload, record):
    layer_ids = entry.get("sublayers", [0])
    layers = [item for item in json.loads(payload)["layers"] if item["layerId"] in layer_ids]
    full_legend = entry["id"] in FULL_LEGENDS or bool(entry.get("dynamicLayers"))
    parts = []
    for layer in layers:
        for symbol in layer["legend"]:
            if not symbol.get("imageData"):
                continue
            file = save_png(base64.b64decode(symbol["imageData"]), f'{entry["id"]}-{len(parts) + 1}')
            if not file:
                continue
            label = symbol.get("label", "").strip() or layer["layerName"]
            parts.append({"label": label if full_legend else entry["title"], "file": file})
            if not full_legend:
                return {"legend": parts}
    if not parts:
        record["error"] = "No usable swatches for the selected publisher layer."
    return {"legend": parts}


def wms_legend(entry, directory):
    name = entry["id"]
    url = request_url(entry["service"], {
        "service": "WMS", "version": "1.3.0", "request": "GetLegendGraphic",
        "layer": entry["layerName"], "style": entry["styleName"], "format": "image/png",
    })
    payload, record = retrieve(url, directory, "legend-" + name)
    record["passed"] = False
    inspect_image(payload, record)
    requests = [record]

    if not record["passed"]:
        capabilities_url = request_url(entry["service"], {
            "service": "WMS", "version": "1.3.0", "request": "GetCapabilities",
        })
        capabilities, capabilities_record = retrieve(capabilities_url, directory, "capabilities-" + name)
        requests.append(capabilities_record)
        try:
            document = ET.fromstring(capabilities)
            layer = next(el for el in document.findall(".//wms:Layer", WMS)
                         if el.findtext("wms:Name", namespaces=WMS) == entry["layerName"])
            style = next(el for el in layer.findall("wms:Style", WMS)
                         if el.findtext("wms:Name", namespaces=WMS) == entry["styleName"])
            resource = style.find("wms:LegendURL/wms:OnlineResource", WMS)
            url = resource.attrib["{" + WMS["xlink"] + "}href"]
            payload, record = retrieve(url, directory, "legend-advertised-" + name)
            record["passed"] = False
            inspect_image(payload, record)
            requests.append(record)
        except (ET.ParseError, StopIteration, AttributeError, KeyError) as exc:
            capabilities_record["error"] = str(exc)

    fields = {}
    if record["passed"]:
        file = save_png(payload, name)
        fields["ramp"] = {"file": file, "alt": "Publisher terrain slope legend, degrees from horizontal"}
    return fields, requests


def write_json(filename, payload):
    path = PROVENANCE / filename
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def main():
    catalogue = json.loads((ROOT / "data" / "catalogue.json").read_text(encoding="utf-8"))
    styles = json.loads((ROOT / "data" / "public_sources" / "public-layer-categories.json").read_text(encoding="utf-8"))["layers"]
    basemap = catalogue["basemap"]
    labels = {**basemap, "id": "basemap_labels", "template": basemap["labelTemplate"]}
    entries = [basemap, labels, *(item for item in catalogue["layers"] if item["type"] in LIVE_TYPES)]
    for entry in entries:
        configure_public_categories(entry, styles)
    PROVENANCE.mkdir(parents=True, exist_ok=True)
    LEGENDS.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(prefix="rez-live-check-") as scratch, ThreadPoolExecutor(max_workers=6) as workers:
        directory = Path(scratch)
        probes = {entry["id"]: workers.submit(probe, entry, directory) for entry in entries}
        requested_legends = {}
        for entry in entries:
            if entry["type"] in {"arcgis", "imageServer"}:
                url = arcgis_legend_url(entry)
                if url not in requested_legends:
                    method = "POST" if entry.get("dynamicLayers") else "GET"
                    requested_legends[url] = workers.submit(retrieve, url, directory, f"legend-{entry['id']}", method)
            elif entry["type"] == "wms":
                requested_legends[entry["id"]] = workers.submit(wms_legend, entry, directory)

        results = {identifier: task.result() for identifier, task in probes.items()}
        write_json("live_checks.json", {
            "method": "One public map image request for each listed representative sample. Visible pixel colours are rendered colours, not class counts.",
            "checks": results,
        })

        legends = {}
        for entry in entries:
            if entry["type"] in {"arcgis", "imageServer"}:
                payload, original_record = requested_legends[arcgis_legend_url(entry)].result()
                record = dict(original_record)
                fields = {}
                if record["http_status"] == 200:
                    try:
                        fields = arcgis_legend(entry, payload, record)
                    except (KeyError, OSError, ValueError) as exc:
                        record["error"] = str(exc)
                legends[entry["id"]] = {**fields, "requests": [record]}
            elif entry["type"] == "wms":
                fields, requests = requested_legends[entry["id"]].result()
                legends[entry["id"]] = {**fields, "requests": requests}
        write_json("live_legends.json", {"layers": legends})

    for result in results.values():
        print(result["id"], result["http_status"], result.get("nontransparent_pixels", 0), result.get("error", ""))
    for identifier, legend in legends.items():
        if not (legend.get("legend") or legend.get("ramp")):
            print(f"{identifier}: legend unavailable")
    return 0 if all(result["passed"] for result in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

