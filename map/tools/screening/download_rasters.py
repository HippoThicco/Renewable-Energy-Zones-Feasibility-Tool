"""Cache public numeric rasters for REZ screening without changing the map.

The original solar and Ontario crop archives are retained. COG extracts are
lossless source-grid windows, not rendered images or resampled display pixels.
Network is required only on first acquisition; subsequent runs verify hashes.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import time
import zipfile

import numpy as np
import rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import Window
import requests


PROJECT = Path(__file__).resolve().parents[2]
DATE = "2026-11-25"
RAW = PROJECT / "data" / "screening" / "raw" / DATE / "rasters"
MANIFEST = PROJECT / "data" / "screening" / "manifests" / "rasters.json"
PILOT = (-80.75, 43.70, -80.0, 44.30)
HALO = (-80.80, 43.65, -79.95, 44.35)
ONTARIO = (-95.25, 41.6, -74.3, 57.05)
WIND_URL = "https://gwa.cdn.nazkamapps.com/country_tifs_v4/CAN_wind-speed_100m.tif"
SOLAR_URL = (
    "https://ftp.maps.canada.ca/pub/nrcan_rncan/Solar-energy_Energie-solaire/"
    "average%20daily%20insolation/GeoTIFFs/"
    "NRCan_Canada_Daily-Average_Insolation_1998-2022_H+00_S+00.tif.aux.zip"
)
CROP_DIRECTORY = "https://agriculture.canada.ca/atlas/data_donnees/annualCropInventory/data_donnees/tif/2025/"
CROP_URL = CROP_DIRECTORY + "aci_2025_on_v1.zip"
CROP_CLASSES_URL = (
    "https://agriculture.canada.ca/atlas/data_donnees/annualCropInventory/"
    "supportdocument_documentdesupport/aci_crop_classifications_iac_classifications_des_cultures.csv"
)
CROP_SERVICE = "https://agriculture.canada.ca/imagery-images/rest/services/annual_crop_inventory/2025/ImageServer"
DEM_STAC = "https://datacube.services.geo.ca/stac/api/collections/mrdem-30/items/mrdem"
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "Ontario-REZ-public-data-screening/1.0"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def relative(path):
    return str(Path(path).relative_to(PROJECT))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".partial")
    partial.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    partial.replace(path)


def asset(path):
    return {"file": relative(path), "bytes": path.stat().st_size, "sha256": digest(path)}


def download(url, path):
    """Keep an immutable successful download with HTTP provenance and hash."""
    sidecar = path.with_suffix(path.suffix + ".download.json")
    if path.exists() and sidecar.exists():
        old = json.loads(sidecar.read_text())
        if old["source_url"] != url or old["sha256"] != digest(path):
            raise RuntimeError(f"Existing raw file fails its integrity record: {path.name}")
        return old
    if path.exists():
        raise RuntimeError(f"Untracked existing raw file: {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".partial")
    for attempt in range(3):
        try:
            with SESSION.get(url, stream=True, timeout=(30, 180)) as response:
                response.raise_for_status()
                h = hashlib.sha256()
                length = 0
                with partial.open("wb") as stream:
                    for chunk in response.iter_content(1024 * 1024):
                        if chunk:
                            stream.write(chunk)
                            h.update(chunk)
                            length += len(chunk)
                announced = response.headers.get("Content-Length")
                if announced and not response.headers.get("Content-Encoding") and int(announced) != length:
                    raise RuntimeError("Incomplete HTTP response")
                record = {
                    "source_url": url, "resolved_url": response.url,
                    "retrieved_utc": now(), "file": relative(path), "bytes": length,
                    "sha256": h.hexdigest(), "http_status": response.status_code,
                    "etag": response.headers.get("ETag"),
                    "last_modified": response.headers.get("Last-Modified"),
                    "content_type": response.headers.get("Content-Type"),
                }
            partial.replace(path)
            write_json(sidecar, record)
            return record
        except Exception:
            partial.unlink(missing_ok=True)
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def metadata(url, filename):
    path = RAW / filename
    record = download(url, path)
    return json.loads(path.read_text()), record


def finite(value):
    return float(value) if value is not None and np.isfinite(value) else None


def describe_raster(path, band=1, pilot=PILOT):
    with rasterio.open(path) as source:
        window = source_window(source, pilot)
        # Sampling only the pilot avoids reading a complete national raster.
        arr = source.read(band, window=window, masked=True)
        values = arr.compressed()
        values = values[np.isfinite(values)]
        if values.size == 0:
            raise RuntimeError(f"No valid pilot pixels in {path.name}")
        result = {
            "crs": source.crs.to_string(), "resolution": [abs(source.transform.a), abs(source.transform.e)],
            "transform": list(source.transform)[:6], "width": source.width, "height": source.height,
            "count": source.count, "dtype": source.dtypes[band - 1], "nodata": finite(source.nodata),
            "nodata_is_nan": bool(source.nodata is not None and np.isnan(source.nodata)),
            "bounds": list(source.bounds),
            "pilot_valid_fraction": float(values.size / arr.size),
            "pilot_statistics": dict(zip(["min", "p05", "median", "p95", "max"], np.percentile(values, [0, 5, 50, 95, 100]).tolist())),
        }
        if np.issubdtype(values.dtype, np.integer) and values.max() <= 255:
            classes, counts = np.unique(values, return_counts=True)
            result["pilot_class_counts"] = {str(int(k)): int(v) for k, v in zip(classes, counts)}
        return result


def source_window(source, bbox):
    bounds = transform_bounds(4326, source.crs, *bbox, densify_pts=41)
    inverse = ~source.transform
    corners = [inverse * (x, y) for x in (bounds[0], bounds[2]) for y in (bounds[1], bounds[3])]
    col0, row0 = math.floor(min(c[0] for c in corners)), math.floor(min(c[1] for c in corners))
    col1, row1 = math.ceil(max(c[0] for c in corners)), math.ceil(max(c[1] for c in corners))
    window = Window(col0, row0, col1 - col0, row1 - row0)
    return window.intersection(Window(0, 0, source.width, source.height))


def crop_source_grid(url, filename, bbox, scope):
    """Read native COG samples by range request, without interpolation."""
    path = RAW / filename
    sidecar = path.with_suffix(".extract.json")
    if path.exists() and sidecar.exists():
        old = json.loads(sidecar.read_text())
        if old["sha256"] != digest(path) or old["source_url"] != url or old["requested_bbox_4326"] != list(bbox):
            raise RuntimeError(f"Existing source extraction fails integrity check: {filename}")
        return path, old
    if path.exists():
        raise RuntimeError(f"Untracked existing source extraction: {filename}")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial.tif")
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS="tif", GDAL_HTTP_TIMEOUT="180", GDAL_HTTP_MAX_RETRY="3"):
        with rasterio.open(url) as source:
            window = source_window(source, bbox)
            profile = source.profile.copy()
            profile.update(driver="GTiff", width=int(window.width), height=int(window.height), count=1,
                           transform=source.window_transform(window), tiled=True,
                           blockxsize=512, blockysize=512, compress="deflate",
                           predictor=3 if np.issubdtype(np.dtype(source.dtypes[0]), np.floating) else 2)
            with rasterio.open(partial, "w", **profile) as dest:
                for _, block in dest.block_windows(1):
                    read_window = Window(window.col_off + block.col_off, window.row_off + block.row_off, block.width, block.height)
                    dest.write(source.read(1, window=read_window), 1, window=block)
                dest.update_tags(SOURCE_URL=url, EXTRACTION="Native source-grid window; no resampling", SCOPE=scope)
            raw_description = {
                "crs": source.crs.to_string(), "shape": [source.height, source.width],
                "transform": list(source.transform)[:6], "dtype": source.dtypes[0],
                "count": source.count, "nodata": finite(source.nodata),
                "nodata_is_nan": bool(source.nodata is not None and np.isnan(source.nodata)),
                "tags": source.tags(),
            }
    partial.replace(path)
    record = {**asset(path), "source_url": url, "retrieved_utc": now(), "requested_bbox_4326": list(bbox),
              "scope": scope, "method": "Native pixel window read from publisher COG. No averaging, resampling, palette conversion or simplification.",
              "source_window": [window.col_off, window.row_off, window.width, window.height],
              "source_raster": raw_description}
    write_json(sidecar, record)
    return path, record


def extract_tif(archive, filename, select):
    path = RAW / filename
    sidecar = path.with_suffix(".extract.json")
    archive_sha = digest(archive)
    if path.exists() and sidecar.exists():
        old = json.loads(sidecar.read_text())
        if old["sha256"] != digest(path) or old["archive_sha256"] != archive_sha:
            raise RuntimeError(f"Existing archive extraction fails integrity: {filename}")
        return path, old
    if path.exists():
        raise RuntimeError(f"Untracked existing archive extraction: {filename}")
    with zipfile.ZipFile(archive) as z:
        selected = [n for n in z.namelist() if select(n)]
        if len(selected) != 1:
            raise RuntimeError(f"Expected one raster in archive, found {selected}")
        member = selected[0]
        info = z.getinfo(member)
        if info.file_size > 8 * 1024 ** 3:
            raise RuntimeError("Unexpectedly large archive member")
        partial = path.with_suffix(".partial.tif")
        with z.open(member) as src, partial.open("wb") as dest:
            shutil.copyfileobj(src, dest, 1024 * 1024)
        if partial.stat().st_size != info.file_size:
            raise RuntimeError("Incomplete archive member extraction")
    partial.replace(path)
    record = {**asset(path), "archive": relative(archive), "archive_sha256": archive_sha,
              "archive_member": member, "method": "Unmodified raster member extracted from original publisher ZIP"}
    write_json(sidecar, record)
    return path, record


def wind():
    path, record = crop_source_grid(WIND_URL, "gwa4-wind-100m-ontario-native.tif", ONTARIO, "Ontario bounding rectangle at native source resolution")
    return {
        "status": "ok", "raster": relative(path), "band": 1, **asset(path),
        "source_url": WIND_URL, "source_reference": "https://globalwindatlas.info/en/download/gis-files",
        "license": "CC BY 4.0; Global Wind Atlas terms", "license_url": "https://globalwindatlas.info/about/TermsOfUse",
        "publisher": "DTU / World Bank, Global Wind Atlas 4.0", "units": "m/s at 100 m above ground",
        "vintage": "GWA4; 2008–2017 model climatology", "retrieved_utc": record["retrieved_utc"],
        "scope": record["scope"], "query_bbox": list(ONTARIO), **describe_raster(path),
        "limitations": ["Mean wind speed is not a capacity factor or site certification.", "Native grid is 0.0025 degrees (nominally 250 m); effective resolution varies geographically.", "Rectangle includes land/water outside Ontario; apply an analysis boundary separately."],
        "provenance": relative(path.with_suffix(".extract.json")),
    }


def solar():
    archive = RAW / "nrcan-solar-ghi-1998-2022-original.zip"
    record = download(SOLAR_URL, archive)
    path, extracted = extract_tif(archive, "nrcan-solar-ghi-1998-2022-original.tif", lambda n: n.endswith("_H+00_S+00.tif"))
    details = describe_raster(path)
    if details["count"] != 13 or details["crs"] != "EPSG:4326":
        raise RuntimeError("Unexpected solar source schema")
    return {
        "status": "ok", "raster": relative(path), "band": 1, **asset(path),
        "source_url": SOLAR_URL, "source_reference": "https://open.canada.ca/data/en/dataset/1ab9f334-1e24-468b-bdc5-c086b3c19c8a",
        "license": "Open Government Licence – Canada", "license_url": "https://open.canada.ca/en/open-government-licence-canada",
        "publisher": "Natural Resources Canada", "units": "kWh/m2/day", "vintage": "1998–2022 annual daily average",
        "retrieved_utc": record["retrieved_utc"], "scope": "Complete original Canada raster, all 13 bands retained; use annual band 1", **details,
        "archive": asset(archive), "provenance": relative(path.with_suffix(".extract.json")),
        "limitations": ["Source resolution is 0.1 degree (roughly 10 km), not the analysis output pixel size.", "Horizontal irradiation is not electrical yield; it does not account for panel design, snow, temperature or losses."],
    }


def crop():
    source_metadata, _ = metadata(CROP_SERVICE + "?f=pjson", "aafc2025-imageserver-metadata.json")
    directory_record = download(CROP_DIRECTORY, RAW / "aafc2025-download-directory.html")
    classes_record = download(CROP_CLASSES_URL, RAW / "aafc-crop-classifications.csv")
    archive = RAW / "aci_2025_on_v1-original.zip"
    record = download(CROP_URL, archive)
    path, extracted = extract_tif(archive, "aci_2025_on_v1-original.tif", lambda n: Path(n).name.lower() == "aci_2025_on_v1.tif")
    confidence, confidence_extracted = extract_tif(archive, "aci_2025_on_confidence_v1-original.tif", lambda n: Path(n).name.lower() == "aci_2025_on_confidence_v1.tif")
    details = describe_raster(path)
    if details["count"] != 1 or not details["dtype"].startswith(("uint", "int")):
        raise RuntimeError("Crop download is not a single-band numeric class raster")
    return {
        "status": "ok", "raster": relative(path), "band": 1, **asset(path),
        "source_url": CROP_URL, "source_reference": "https://open.canada.ca/data/en/dataset/89073037-d2fc-4a6d-9ce9-f0b1bcb48745",
        "license": "Open Government Licence – Canada", "license_url": "https://open.canada.ca/en/open-government-licence-canada",
        "publisher": "Agriculture and Agri-Food Canada", "units": "Original AAFC integer class code",
        "vintage": "2025 growing season; Ontario version 1", "retrieved_utc": record["retrieved_utc"],
        "scope": "Complete original Ontario numeric crop/land-cover raster", **details,
        "archive": asset(archive), "class_lookup": classes_record, "provenance": relative(path.with_suffix(".extract.json")),
        "confidence_raster": {**asset(confidence), **describe_raster(confidence), "units": "Publisher confidence code; interpret using AAFC product specification before thresholding"},
        "limitations": ["Crop classification is satellite-derived and does not establish official agricultural designations or tenure.", "Use nearest-neighbour/mode resampling only; class numbers are categorical, not continuous.", "Missing/unclassified pixels must remain unknown."],
    }


def slope_degrees(z, xres, yres):
    """Central finite differences; preserve unknowns and mask the outer edge."""
    if xres <= 0 or yres <= 0:
        raise ValueError("Terrain pixel spacing must be positive")
    z = np.asarray(z, dtype="float64")
    if z.ndim != 2 or min(z.shape) < 3:
        raise ValueError("Terrain array must be 2D with at least three rows and columns")
    dy, dx = np.gradient(z, yres, xres, edge_order=1)
    values = np.degrees(np.arctan(np.hypot(dx, dy))).astype("float32")
    valid = np.isfinite(z)
    full_neighbour = valid.copy()
    full_neighbour[1:, :] &= valid[:-1, :]
    full_neighbour[:-1, :] &= valid[1:, :]
    full_neighbour[:, 1:] &= valid[:, :-1]
    full_neighbour[:, :-1] &= valid[:, 1:]
    full_neighbour[[0, -1], :] = False
    full_neighbour[:, [0, -1]] = False
    values[~full_neighbour] = np.nan
    return values


def slope():
    stac, stac_record = metadata(DEM_STAC, "mrdem-stac-item.json")
    source_url = stac["assets"]["dtm"]["href"]
    dem, extracted = crop_source_grid(source_url, "mrdem30-dtm-pilot-native.tif", HALO, "Wellington–Dufferin pilot plus 0.05 degree halo; native 30 m grid")
    path = RAW / "mrdem30-slope-pilot-derived.tif"
    sidecar = path.with_suffix(".derive.json")
    dem_sha = digest(dem)
    if path.exists() and sidecar.exists():
        derivation = json.loads(sidecar.read_text())
        if derivation["sha256"] != digest(path) or derivation["dem_sha256"] != dem_sha:
            raise RuntimeError("Slope derivation integrity mismatch")
    elif path.exists():
        raise RuntimeError("Untracked existing slope raster")
    else:
        with rasterio.open(dem) as src:
            if not src.crs.is_projected:
                raise RuntimeError("Terrain derivatives require a metre-based projected DEM")
            z = src.read(1, masked=True).filled(np.nan).astype("float64")
            values = slope_degrees(z, abs(src.transform.a), abs(src.transform.e))
            profile = src.profile.copy()
            profile.update(dtype="float32", nodata=np.nan, count=1, compress="deflate", predictor=3)
            partial = path.with_suffix(".partial.tif")
            with rasterio.open(partial, "w", **profile) as dst:
                dst.write(values, 1)
                dst.update_tags(UNITS="degrees", DERIVATION="Central finite difference on source 30 m DTM; atan(sqrt(dx^2+dy^2)); missing/edge cells masked")
        partial.replace(path)
        derivation = {**asset(path), "dem": relative(dem), "dem_sha256": dem_sha,
                      "method": "Central finite difference dz/dx,dz/dy at native 30 m projected spacing; slope degrees = atan(hypot(dz/dx,dz/dy))*180/pi. Native edge pixels and any nodata-neighbour pixels excluded.",
                      "derived_utc": now(), "units": "degrees from horizontal"}
        write_json(sidecar, derivation)
    return {
        "status": "ok", "raster": relative(path), "band": 1, **asset(path),
        "source_url": source_url, "source_reference": "https://open.canada.ca/data/en/dataset/18752265-bda3-498c-a4ba-9dfe68cb98da",
        "license": "Open Government Licence – Canada; includes modified Copernicus DEM data",
        "license_url": "https://open.canada.ca/en/open-government-licence-canada",
        "publisher": "Natural Resources Canada", "units": "degrees from horizontal", "vintage": stac["properties"].get("datetime"),
        "retrieved_utc": extracted["retrieved_utc"], "scope": extracted["scope"], "query_bbox": list(HALO),
        **describe_raster(path), "native_dem": {**asset(dem), **describe_raster(dem), "units": "metres"},
        "stac_metadata": stac_record, "provenance": relative(sidecar),
        "limitations": ["Slope is derived locally by the documented finite-difference method, not copied from the styled WMS image.", "30 m terrain cannot prove geotechnical suitability or detailed grading costs.", "Coverage is limited to the pilot and halo; no Ontario-wide terrain claim."],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layers", nargs="*", metavar="LAYER", help="wind, solar, crop_cover, slope; all when omitted")
    args = parser.parse_args()
    selected = args.layers or ["wind", "solar", "crop_cover", "slope"]
    invalid = set(selected) - {"wind", "solar", "crop_cover", "slope"}
    if invalid:
        parser.error("Unknown raster layer(s): " + ", ".join(sorted(invalid)))
    RAW.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {
        "snapshot_date": DATE, "pilot_bbox_4326": list(PILOT), "layers": {},
        "scope_note": "Province/national resource snapshots plus pilot terrain; local research preparation only. No change to the published map.",
    }
    failed = False
    jobs = {"wind": wind, "solar": solar, "crop_cover": crop, "slope": slope}
    for name in selected:
        print(f"Acquiring {name}", flush=True)
        try:
            result = jobs[name]()
            manifest["layers"][name] = result
            print(f"{name}: {result['bytes']:,} bytes; pilot valid {result['pilot_valid_fraction']:.3%}", flush=True)
        except Exception as exc:
            failed = True
            manifest["layers"][name] = {"status": "unavailable", "attempted_utc": now(), "error": str(exc), "limitations": ["Do not interpret unavailable data as favourable screening evidence."]}
            print(f"{name}: {type(exc).__name__}: {exc}", flush=True)
        manifest["updated_utc"] = now()
        write_json(MANIFEST, manifest)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
