"""Retain all-location water evidence and future offshore scope without enabling it.

This companion table joins by original cell_id. It never supplies fitted features,
changes a screening class or removes water records because an onshore run excludes them.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = ROOT/'outputs/clustering/2026-11-25-wellington-dufferin-01'
CONFIG = ROOT/'data/clustering/technology_scope_context.json'
CATALOG = ROOT/'data/clustering/offshore_waterbody_catalog.json'


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def annotate(row):
    fraction = row.get('water_fraction')
    if fraction is None:
        observation = 'water_overlap_unknown'
    else:
        fraction = float(fraction)
        if not math.isfinite(fraction) or not 0 <= fraction <= 1:
            raise ValueError('Invalid water fraction: '+str(row.get('cell_id')))
        observation = 'mapped_water_retained_for_future_review' if fraction > 0 else 'no_mapped_water_overlap'
    return {
        'cell_id': row['cell_id'],
        'latitude': row.get('latitude'), 'longitude': row.get('longitude'),
        'water_fraction': fraction,
        'waterbody_names': row.get('waterbody_names'),
        'waterbody_types': row.get('waterbody_types'),
        'water_context': observation,
        'offshore_wind_assessment': 'not_assessed',
        'offshore_scenario_enabled': False,
        'water_depth_m': None, 'distance_to_shore_m': None,
        'offshore_jurisdiction_status': 'not_delineated',
        'offshore_policy_review': 'required_before_future_use'
    }


def build(output, baseline=DEFAULT_BASELINE):
    output, baseline = output.resolve(), baseline.resolve()
    if output.exists():
        raise ValueError('Choose a new context folder; existing outputs are preserved')
    config, catalog, table = read(CONFIG), read(CATALOG), read(baseline/'location_table.json')
    if config['profiles']['offshore_wind']['enabled']:
        raise ValueError('This exporter cannot activate an offshore model')
    rows = [annotate(row) for row in table['rows']]
    labels = {
        'cell_id': 'Original cell ID; joins to the unfiltered location table',
        'latitude': 'Original parent centre latitude; not an offshore project location',
        'longitude': 'Original parent centre longitude; not an offshore project location',
        'water_fraction': 'Mapped water area fraction from the original evidence table; not an offshore suitability value',
        'waterbody_names': 'Original published waterbody names; no name inferred from proximity',
        'waterbody_types': 'Original published waterbody types',
        'water_context': 'Presence/absence/unknown in retained mapped evidence; absence is not proof of dry land',
        'offshore_wind_assessment': 'Always not_assessed; a water flag does not establish feasibility',
        'offshore_scenario_enabled': 'Always false; metadata is not used by screening or clustering',
        'water_depth_m': 'Reserved field; null until a cited bathymetry source is evaluated',
        'distance_to_shore_m': 'Reserved field; null until an appropriate shoreline source is evaluated',
        'offshore_jurisdiction_status': 'Unknown water jurisdiction; do not use the land/cartographic Ontario mask',
        'offshore_policy_review': 'Dated policy observations must be revisited before a future offshore scenario'
    }
    columns = [{'key': k, 'description': v, 'role': 'future_context_only', 'clustering_feature': False}
               for k, v in labels.items()]
    metadata = {'schema_version': 1, 'date': '2026-11-27', 'row_count': len(rows),
                'join_key': 'cell_id', 'population': 'All original locations, including onshore-excluded water',
                'baseline_run': str(baseline.relative_to(ROOT)),
                'mapped_water_rows': sum(r['water_context'] == 'mapped_water_retained_for_future_review' for r in rows),
                'public_sources_only': True, 'affects_screening': False, 'affects_clustering': False,
                'offshore_enabled': False, 'offshore_feasibility': 'not_assessed',
                'regional_limit': 'The Wellington–Dufferin pilot is inland; it does not sample the requested Great Lakes areas. Their saved public source records are retained separately in the waterbody catalogue.',
                'unknowns': 'Null depth and shore distance are missing measurements, never zero.',
                'technology_scope': config,
                'input_fingerprints': {str(p.relative_to(ROOT)): sha(p) for p in [CONFIG, CATALOG, baseline/'location_table.json', baseline/'source_manifest.json']}}
    output.mkdir(parents=True)
    (output/'Location Water Context.json').write_text(json.dumps({'metadata': metadata, 'columns': columns, 'rows': rows}, indent=2, ensure_ascii=False, allow_nan=False)+'\n')
    with (output/'Location Water Context.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(labels))
        writer.writeheader(); writer.writerows(rows)
    (output/'Waterbody Research Catalogue.json').write_text(json.dumps(catalog, indent=2, ensure_ascii=False, allow_nan=False)+'\n')
    with (output/'Column Dictionary.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(columns[0])); writer.writeheader(); writer.writerows(columns)
    print(json.dumps({'context_folder': str(output), 'all_locations_retained': len(rows),
                      'mapped_water_rows': metadata['mapped_water_rows'], 'offshore_enabled': False}))
    return metadata


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--baseline', type=Path, default=DEFAULT_BASELINE)
    a = p.parse_args()
    build(a.output, a.baseline)
