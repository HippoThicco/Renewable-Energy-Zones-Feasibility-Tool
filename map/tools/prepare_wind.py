"""Prepare an Ontario-size display preview directly from the licensed public GWA4 COG."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds, transform_geom, reproject, Resampling
from rasterio.windows import from_bounds as window_from_bounds

if __package__:
    from .resource_values import write_value_grid
else:
    from resource_values import write_value_grid

WIND_URL = 'https://gwa.cdn.nazkamapps.com/country_tifs_v4/CAN_wind-speed_100m.tif'
ONTARIO_BBOX = (-95.25, 41.6, -74.3, 57.05)
PIXEL_HEIGHT = 1900
WIND_BREAKS = np.array([4, 5, 6, 7, 8, 9, 10], dtype=float)
WIND_COLORS = np.array([
    [24, 44, 78],
    [32, 72, 117],
    [40, 105, 154],
    [42, 143, 169],
    [75, 177, 164],
    [164, 209, 133],
    [255, 228, 123],
], dtype=np.uint8)


def prepare_wind(output: Path, boundary: Path | None, pixel_height: int, values_output: Path | None = None) -> None:
    src_bounds = ONTARIO_BBOX
    dst_bounds = transform_bounds(4326, 3857, *src_bounds)
    width = round((dst_bounds[2] - dst_bounds[0]) / (dst_bounds[3] - dst_bounds[1]) * pixel_height)
    dst_transform = from_bounds(*dst_bounds, width, pixel_height)
    preview = np.full((pixel_height, width), np.nan, dtype='float32')

    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', CPL_VSIL_CURL_ALLOWED_EXTENSIONS='tif'):
        with rasterio.open(WIND_URL) as source:
            window = window_from_bounds(*src_bounds, source.transform).round_offsets().round_lengths()
            src_shape = (int(window.height / 4), int(window.width / 4))
            src_preview = source.read(1, window=window, out_shape=src_shape, resampling=Resampling.average)
            read_transform = source.window_transform(window)
            read_transform *= read_transform.scale(window.width / src_shape[1], window.height / src_shape[0])

    reproject(
        src_preview,
        preview,
        src_transform=read_transform,
        src_crs='EPSG:4326',
        src_nodata=np.nan,
        dst_transform=dst_transform,
        dst_crs='EPSG:3857',
        dst_nodata=np.nan,
        resampling=Resampling.bilinear,
    )

    if boundary is not None:
        geojson = json.loads(boundary.read_text())
        geometries = [feature['geometry'] for feature in geojson['features'] if feature['geometry']]
        projected = [transform_geom('EPSG:4326', 'EPSG:3857', geom) for geom in geometries]
        outside = geometry_mask(projected, preview.shape, dst_transform)
        preview[outside] = np.nan

    valid = np.isfinite(preview)
    if not valid.any():
        raise RuntimeError('The Ontario crop had no valid wind pixels.')
    rgba = np.zeros((*preview.shape, 4), dtype='uint8')
    for channel in range(3):
        rgba[valid, channel] = np.interp(preview[valid], WIND_BREAKS, WIND_COLORS[:, channel]).round().astype('uint8')
    rgba[valid, 3] = 255

    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba).save(output, optimize=True)
    meta = {
        'source_url': WIND_URL,
        'source_data_version': 'Global Wind Atlas 4.0 (2008–2017 climatology)',
        'source_reference': 'https://globalwindatlas.info/en/download/gis-files',
        'license': 'CC BY 4.0',
        'license_url': 'https://globalwindatlas.info/about/TermsOfUse',
        'units': 'm/s at 100 m above ground',
        'source_pixel_spacing_degrees': 0.0025,
        'display_crs': 'EPSG:3857',
        'display_bounds_epsg4326': src_bounds,
        'display_bounds_epsg3857': dst_bounds,
        'display_width': width,
        'display_height': pixel_height,
        'valid_display_pixels': int(valid.sum()),
        'display_percentiles': dict(zip(['min','p05','median','p95','max'], np.percentile(preview[valid], [0,5,50,95,100]).tolist())),
        'boundary_clipped': boundary is not None,
        'boundary_sha256': hashlib.sha256(boundary.read_bytes()).hexdigest() if boundary else None,
        'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
    }
    if values_output is not None:
        meta["values_sha256"] = write_value_grid(preview, valid, values_output)
    output.with_suffix('.json').write_text(json.dumps(meta, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--boundary', type=Path, help='Ontario EPSG:4326 publication boundary as a GeoJSON FeatureCollection')
    parser.add_argument('--height', type=int, default=PIXEL_HEIGHT)
    parser.add_argument('--values-output', type=Path, help='Optional numerical grid for map inspection')
    args = parser.parse_args()
    prepare_wind(args.output, args.boundary, args.height, args.values_output)
