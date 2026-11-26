"""Retrieve public REZ display data as GeoJSON using the publishers' services."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


LIO = 'https://ws.lioservices.lrc.gov.on.ca/arcgis2/rest/services/LIO_OPEN_DATA'
LIO03 = f'{LIO}/LIO_Open03/MapServer'
LIO05 = f'{LIO}/LIO_Open05/MapServer'
GEN = 'https://geoappext.nrcan.gc.ca/arcgis/rest/services/Energy/clean_energy_generating_stations_fgp/MapServer/0'
WIND = 'https://maps-cartes.services.geo.ca/server_serveur/rest/services/NRCan/wind_turbine_database2_en/MapServer/7'

GRID_LAYERS = {
    'ontario': (f'{LIO03}/0', '1=1', {'OFFICIAL_NAME': 'name'}, 0.002),
    'hydro_lines': (f'{LIO05}/11', 'CLASS_SUBTYPE_NUM IN (1114,1429)', {
        'CLASS_SUBTYPE': 'type', 'OGF_ID': 'source_id',
        'OPERATING_STATUS_IND': 'recorded_operating_indicator', 'LOCATION_ACCURACY': 'location_accuracy',
    }, 0.00045),
    'hydro_sites': (f'{LIO05}/10', 'CLASS_SUBTYPE_NUM=1115', {
        'CLASS_SUBTYPE': 'type', 'OGF_ID': 'source_id', 'LOCATION_DESCR': 'source_description',
        'OPERATING_STATUS_IND': 'recorded_operating_indicator', 'LOCATION_ACCURACY': 'location_accuracy',
    }, None),
    'clean_generation': (GEN, "PROVTERR='ON'", {
        'STATION': 'name', 'STATION_OW': 'operator', 'MEGAWATTS': 'published_capacity_mw',
        'CLEAN_TYPE': 'type', 'COM_DATE2': 'commission_date',
    }, None),
    'wind_turbines': (WIND, '1=1', {
        'Project_Name': 'name', 'Turbine_Identifier': 'turbine', 'Model': 'model',
        'Turbine_Rated_Capacity_kW': 'rated_capacity_kw', 'Hub_Height_m': 'hub_height_m',
        'Commissioning': 'commissioning',
    }, None),

}


def fetch(service, params):
    url = service + '/query?' + urlencode(params)
    with urlopen(url, timeout=45) as response:
        payload = json.load(response)
    if 'error' in payload:
        raise ValueError(payload['error'])
    return payload


def compact_properties(properties, fields):
    values = {}
    for field, label in fields.items():
        value = properties.get(field)
        if isinstance(value, str):
            value = ' '.join(value.split())[:180]
        if value is not None and value != '':
            values[label] = value
    return values


def retrieve(name, directory):
    service, where, fields, offset = GRID_LAYERS[name]
    count = fetch(service, {'where': where, 'returnCountOnly': 'true', 'f': 'json'})['count']
    if not count:
        raise ValueError(f'No matching features for {name}')
    base_params = {
        'where': where, 'f': 'geojson', 'outSR': 4326, 'returnGeometry': 'true',
        'geometryPrecision': 5, 'outFields': 'OBJECTID,' + ','.join(fields),
        'orderByFields': 'OBJECTID ASC',
    }
    if offset is not None:
        base_params['maxAllowableOffset'] = offset
    features = []
    seen = set()
    while len(seen) < count:
        page = fetch(service, {**base_params, 'resultOffset': len(seen), 'resultRecordCount': 1000})
        received = page['features']
        if not received:
            raise ValueError(f'{name}: received {len(seen)} of {count} source records')
        for feature in received:
            source_id = feature['properties']['OBJECTID']
            if source_id in seen:
                raise ValueError(f'{name}: duplicate OBJECTID {source_id}')
            seen.add(source_id)
            if not feature.get('geometry'):
                continue
            properties = compact_properties(feature['properties'], fields)
            features.append({'type': 'Feature', 'id': source_id, 'geometry': feature['geometry'], 'properties': properties})
    if len(seen) != count:
        raise ValueError(f'{name}: expected {count} source records, received {len(seen)}')
    if not features:
        raise ValueError(f'{name}: no display geometry')
    file_data = json.dumps({'type': 'FeatureCollection', 'features': features}, ensure_ascii=False, separators=(',', ':')).encode() + b'\n'
    (directory / f'{name}.geojson').write_bytes(file_data)
    result = {
        'service': service, 'where': where, 'query': base_params,
        'source_feature_count': len(seen), 'display_feature_count': len(features),
        'file': f'{name}.geojson', 'bytes': len(file_data), 'sha256': hashlib.sha256(file_data).hexdigest(),
        'retrieved_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }
    print(name, result['display_feature_count'], result['bytes'], result['sha256'], flush=True)
    return name, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('layers', choices=tuple(GRID_LAYERS), nargs='+')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report_path = args.output / 'grid_provenance.json'
    reports = json.loads(report_path.read_text()) if report_path.exists() else {}
    errors = {}
    with ThreadPoolExecutor() as pool:
        jobs = {name: pool.submit(retrieve, name, args.output) for name in args.layers}
        for name, job in jobs.items():
            try:
                _, reports[name] = job.result()
            except (OSError, ValueError, KeyError) as exc:
                errors[name] = str(exc)
                print(name, str(exc), flush=True)
    report_path.write_text(json.dumps(reports, indent=2) + '\n')
    return bool(errors)


if __name__ == '__main__':
    raise SystemExit(main())
