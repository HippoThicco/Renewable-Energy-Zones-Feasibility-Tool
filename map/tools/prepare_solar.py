"""Prepare the annual average Ontario GHI display from NRCan's official GeoTIFF ZIP."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from PIL import Image
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds, transform_geom, reproject, Resampling

if __package__:
    from .resource_values import write_value_grid
else:
    from resource_values import write_value_grid

SOLAR_URL = (
    'https://ftp.maps.canada.ca/pub/nrcan_rncan/Solar-energy_Energie-solaire/'
    'average%20daily%20insolation/GeoTIFFs/'
    'NRCan_Canada_Daily-Average_Insolation_1998-2022_H+00_S+00.tif.aux.zip'
)
ONTARIO_BBOX = (-95.25, 41.6, -74.3, 57.05)
PIXEL_HEIGHT = 1900
SOLAR_BREAKS = np.array([2.6, 2.8, 3.0, 3.2, 3.4, 3.6, 3.8], dtype=float)
SOLAR_COLORS = np.array([
    [69, 29, 86],
    [111, 36, 105],
    [157, 51, 110],
    [199, 71, 96],
    [232, 111, 68],
    [248, 163, 70],
    [255, 225, 128],
], dtype=np.uint8)


def prepare_solar(archive: Path, output: Path, boundary: Path | None, pixel_height: int, values_output: Path | None = None) -> None:
    dst_bounds = transform_bounds(4326, 3857, *ONTARIO_BBOX)
    width = round((dst_bounds[2] - dst_bounds[0]) / (dst_bounds[3] - dst_bounds[1]) * pixel_height)
    dst_transform = from_bounds(*dst_bounds, width, pixel_height)
    preview = np.full((pixel_height, width), np.nan, dtype='float32')

    with ZipFile(archive) as zip_file:
        names = [name for name in zip_file.namelist() if name.endswith('_H+00_S+00.tif')]
    if len(names) != 1:
        raise RuntimeError('The archive must contain one horizontal-surface insolation GeoTIFF.')
    with rasterio.open(f'zip://{archive.resolve()}!{names[0]}') as source:
        if source.count != 13 or source.crs.to_epsg() != 4326:
            raise RuntimeError('Unexpected NRCan source raster schema.')
        source_spacing = abs(source.transform.a)
        reproject(
            source.read(1).astype('float32'),
            preview,
            src_transform=source.transform,
            src_crs=source.crs,
            src_nodata=source.nodata,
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
        raise RuntimeError('The Ontario crop had no valid solar pixels.')
    rgba = np.zeros((*preview.shape, 4), dtype='uint8')
    for channel in range(3):
        rgba[valid, channel] = np.interp(preview[valid], SOLAR_BREAKS, SOLAR_COLORS[:, channel]).round().astype('uint8')
    rgba[valid, 3] = 255
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba).save(output, optimize=True)

    metadata = {
        'source_url': SOLAR_URL,
        'source_archive_sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
        'source_raster': names[0],
        'source_band': 1,
        'source_data_version': '1998–2022 annual average, horizontal surface',
        'source_reference': 'https://open.canada.ca/data/dataset/1ab9f334-1e24-468b-bdc5-c086b3c19c8a',
        'license': 'Open Government Licence – Canada',
        'license_url': 'https://open.canada.ca/en/open-government-licence-canada',
        'units': 'kWh/m²/day',
        'source_pixel_spacing_degrees': source_spacing,
        'display_crs': 'EPSG:3857',
        'display_bounds_epsg4326': ONTARIO_BBOX,
        'display_bounds_epsg3857': dst_bounds,
        'display_width': width,
        'display_height': pixel_height,
        'valid_display_pixels': int(valid.sum()),
        'display_percentiles': dict(zip(['min', 'p05', 'median', 'p95', 'max'], np.percentile(preview[valid], [0, 5, 50, 95, 100]).tolist())),
        'boundary_clipped': boundary is not None,
        'boundary_sha256': hashlib.sha256(boundary.read_bytes()).hexdigest() if boundary else None,
        'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
    }
    if values_output is not None:
        metadata["values_sha256"] = write_value_grid(preview, valid, values_output)
    output.with_suffix('.json').write_text(json.dumps(metadata, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='Official NRCan horizontal-surface GeoTIFF ZIP')
    parser.add_argument('output', type=Path)
    parser.add_argument('--boundary', type=Path, help='Ontario EPSG:4326 publication boundary as a GeoJSON FeatureCollection')
    parser.add_argument('--height', type=int, default=PIXEL_HEIGHT)
    parser.add_argument('--values-output', type=Path, help='Optional numerical grid for map inspection')
    args = parser.parse_args()
    prepare_solar(args.archive, args.output, args.boundary, args.height, args.values_output)
