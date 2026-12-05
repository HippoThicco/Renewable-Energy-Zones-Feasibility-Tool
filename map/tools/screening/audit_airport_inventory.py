"""Read-only audit of saved public airport geography and pilot terrain.

Run with the project's mapping environment and an explicit new output path.
No project data or published results are modified. Distances are to the study
rectangle, not aviation reference-point distances or regulatory surfaces.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
from pyproj import Transformer
import rasterio
from shapely.geometry import box


DEFAULT_PROJECT = Path(__file__).resolve().parents[2]
PATHS = {
    'airports': 'data/screening/raw/2026-11-25/vectors/airports/airports.geojson',
    'airport_record': 'data/screening/raw/2026-11-25/vectors/airports/record.json',
    'airport_metadata': 'data/screening/raw/2026-11-25/vectors/airports/metadata.json',
    'screened_inputs': 'outputs/clustering/2026-11-27-wellington-dufferin-screened-01/screened_inputs.json',
    'terrain': 'data/screening/raw/2026-11-25/rasters/mrdem30-dtm-pilot-native.tif',
    'terrain_extract_record': 'data/screening/raw/2026-11-25/rasters/mrdem30-dtm-pilot-native.extract.json',
    'terrain_stac': 'data/screening/raw/2026-11-25/rasters/mrdem-stac-item.json',
    'regional_vector_masks_code': 'tools/screening/regional_vector_masks.py',
    'regional_run_code': 'tools/screening/regional_run.py',
    'regional_rules_code': 'tools/screening/regional_rules.py',
}


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text())


def scalar(value):
    if isinstance(value, np.generic):
        return value.item()
    return value


def build(project):
    paths = {key: project / value for key, value in PATHS.items()}
    inputs = read(paths['screened_inputs'])
    wind = inputs['technologies']['wind']
    solar = inputs['technologies']['solar']
    bounds = wind['bounds_projected']
    crs = wind['crs']
    assert bounds == solar['bounds_projected'] and crs == solar['crs']
    study = box(*bounds)
    record = read(paths['airport_record'])
    metadata = read(paths['airport_metadata'])
    raw = gpd.read_file(paths['airports'])
    projected = raw.to_crs(crs)
    distance_m = projected.geometry.distance(study)
    intersects = projected.geometry.intersects(study)
    assert len(raw) == record['feature_count']
    fields = ['OBJECTID', 'OGF_ID', 'NAME', 'AIRPORT_IDENT', 'AIRPORT_TYPE',
              'STATUS', 'LATITUDE', 'LONGITUDE', 'ELEVATION',
              'LOCATION_ACCURACY', 'EFFECTIVE_DATETIME', 'SYSTEM_DATETIME',
              'GEOMETRY_UPDATE_DATETIME', 'SOURCE_DETAIL']
    selected = []
    for index in raw.index[distance_m <= 30000]:
        row = raw.loc[index]
        geom = row.geometry
        pgeom = projected.loc[index].geometry
        point = geom.representative_point()
        selected.append({
            'attributes': {field: scalar(row[field]) for field in fields},
            'geometry_type': geom.geom_type,
            'geometry_valid': bool(geom.is_valid),
            'geometry_bounds_wgs84': [float(v) for v in geom.bounds],
            'representative_point_wgs84': [point.x, point.y],
            'source_polygon_area_m2_in_study_crs': float(pgeom.area),
            'distance_to_study_polygon_m': float(distance_m.loc[index]),
            'distance_to_study_polygon_km': float(distance_m.loc[index] / 1000),
            'intersects_study_polygon': bool(intersects.loc[index]),
        })
    selected.sort(key=lambda item: (item['distance_to_study_polygon_m'], item['attributes']['OBJECTID']))
    step = wind['cell_size_m']
    xs, ys = np.meshgrid(np.arange(bounds[0] + step / 2, bounds[2], step),
                         np.arange(bounds[1] + step / 2, bounds[3], step))
    with rasterio.open(paths['terrain']) as terrain:
        xx, yy = Transformer.from_crs(crs, terrain.crs, always_xy=True).transform(xs.ravel(), ys.ravel())
        values = np.ma.array([value[0] for value in terrain.sample(zip(xx, yy), masked=True)])
        valid = (~np.ma.getmaskarray(values)) & np.isfinite(values.data)
        if terrain.nodata is not None:
            valid &= values.data != terrain.nodata
        terrain_result = {
            'source_url': read(paths['terrain_extract_record'])['source_url'],
            'native_horizontal_crs': terrain.crs.to_string(),
            'native_pixel_size': list(terrain.res),
            'native_bounds': list(terrain.bounds),
            'source_epoch': read(paths['terrain_stac'])['properties']['datetime'],
            'sample_locations': 'Original 1 km parent-cell centres across the full study rectangle',
            'sampling': 'Transform each centre to native terrain CRS, read containing native source pixel, no averaging or resampling',
            'sample_count': int(values.size),
            'valid_sample_count': int(np.count_nonzero(valid)),
            'missing_sample_count': int(np.count_nonzero(~valid)),
            'minimum_sampled_ground_elevation_m': float(values.data[valid].min()),
            'maximum_sampled_ground_elevation_m': float(values.data[valid].max()),
            'vertical_reference': {
                'units': 'metres',
                'datum': 'CGVD2013',
                'epsg': 6647,
                'evidence_url': 'https://download-telecharger.services.geo.ca/pub/elevation/dem_mne/MRDEM_MNEMR/CanElevation-MRDEM-Product-Specifications.pdf',
                'evidence_section': '6.2',
                'verification': 'Publisher specification verified externally by parent agent on 2026-11-27; not inferred from raster horizontal CRS',
            },
            'limits': [
                'Centre samples establish availability at those points, not an all-pixel completeness audit.',
                '30 m terrain is not a survey-grade turbine-base elevation.',
                'Airport-specific allowable-elevation surfaces and compatible vertical references remain necessary to assess turbine blade-tip heights.',
            ],
        }
    code = paths['regional_vector_masks_code'].read_text()
    assert '"buffer_m": 6000' in code and 'all_touched=True' in code
    return {
        'audit_date': '2026-11-27',
        'scope': 'Read-only local saved-source inventory; no regulatory clearance and no map change',
        'project_root': str(project),
        'script_sha256': sha256(Path(__file__).resolve()),
        'sources': {key: {'path': str(path), 'project_relative_path': PATHS[key], 'sha256': sha256(path)}
                    for key, path in paths.items()},
        'study': {'bounds_projected': bounds, 'crs': crs, 'parent_cell_size_m': step,
                  'parent_cell_count': wind['parent_cell_count'],
                  'definition': wind['region']},
        'airport_source': {
            'source_url': record['source_url'], 'endpoint': record['endpoint'],
            'publisher': record['publisher'], 'licence': record['license'],
            'retrieved_utc': record['retrieved_utc'], 'feature_count': len(raw),
            'geometry_counts': dict(Counter(raw.geometry.geom_type)),
            'status_counts': dict(Counter(raw['STATUS'])),
            'type_counts': dict(Counter(raw['AIRPORT_TYPE'])),
            'published_date_fields': record['published_date_fields'],
            'source_limitations': record['limitations'],
            'field_limitations': [
                'Every saved STATUS is Unknown; current operation and inventory completeness are not established.',
                'The effective-date fields are March 2012; retrieval in 2026 does not establish current condition.',
                'ELEVATION units and vertical datum are not documented in the saved field definitions; do not assume metres or use for clearance calculations.',
                'LONGITUDE attribute values are positive west in these records; actual GeoJSON geometry uses negative western longitude.',
                'Representative points and polygon distances are inventory geometry calculations, not verified airport reference points or regulatory-distance measurements.',
            ],
            'elevation_field_definition': next(field for field in metadata['fields'] if field['name'] == 'ELEVATION'),
        },
        'selection': {
            'method': 'Full source polygons reprojected to study CRS; minimum planar geometry distance to study rectangle',
            'threshold_m': 30000,
            'counts': {'intersect_study': int(intersects.sum()),
                       'within_6km_of_study': int((distance_m <= 6000).sum()),
                       'within_15km_of_study': int((distance_m <= 15000).sum()),
                       'within_30km_of_study': int((distance_m <= 30000).sum())},
            'intersecting_airport_ids': [f['attributes']['OBJECTID'] for f in selected if f['intersects_study_polygon']],
        },
        'airports_within_30km': selected,
        'current_screening_proxy': {
            'wind': '6000 m buffer from mapped airport polygons, not airport reference points, rasterized all_touched on the 250 m provincial grid',
            'wind_buffer_implementation': 'Circumscribed 64-edge approximation, radius=6000/cos(pi/64), conservatively enclosing nominal distance',
            'solar': 'Mapped airport polygons trigger review; no wind 6000 m buffer transferred to solar',
            'state': 'uncertain/local review for both in saved active results',
            'basis': 'Study proxy, not verified statutory obstacle-limitation or radar surface',
        },
        'terrain': terrain_result,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', type=Path, default=DEFAULT_PROJECT)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError('Choose a new output path to preserve completed audits')
    result = build(args.project)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps({'output': str(args.output), 'counts': result['selection']['counts'],
                      'terrain_samples': result['terrain']['valid_sample_count']}))

