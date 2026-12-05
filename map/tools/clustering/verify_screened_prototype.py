"""Independent saved-output checks for the screened two-stage REZ experiment.

This audit does not import either producer. It checks analytical consistency,
not development permission or the completeness of public inventories.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

import numpy as np
from pyproj import Transformer
import rasterio
from rasterio.features import rasterize, shapes
from rasterio.windows import Window
import shapely
from shapely.geometry import box, shape

ROOT = Path(__file__).resolve().parents[2]


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def require(condition, label):
    if not condition:
        raise AssertionError(label)


def close(actual, expected, label, atol=1e-8, rtol=1e-8):
    require(np.allclose(actual, expected, atol=atol, rtol=rtol, equal_nan=True),
            label + ': numerical disagreement')


def native_values(path, x, y, input_crs):
    """Direct source-cell lookup, independently of the producer's raster warp."""
    with rasterio.open(path) as ds:
        xx, yy = Transformer.from_crs(input_crs, ds.crs, always_xy=True).transform(x, y)
        inv = ~ds.transform
        cc = np.floor(inv.a * xx + inv.b * yy + inv.c).astype('int64')
        rr = np.floor(inv.d * xx + inv.e * yy + inv.f).astype('int64')
        require(np.all((rr >= 0) & (rr < ds.height) & (cc >= 0) & (cc < ds.width)),
                'Native raster does not cover requested points: ' + str(path))
        r0, r1, c0, c1 = int(rr.min()), int(rr.max()) + 1, int(cc.min()), int(cc.max()) + 1
        arr = ds.read(1, window=Window(c0, r0, c1-c0, r1-r0), masked=True)
        vals = arr[rr-r0, cc-c0]
        require(not np.ma.getmaskarray(vals).any(), 'Native nodata at retained sample')
        require(np.isfinite(vals.data).all(), 'Native non-finite sample')
        return np.asarray(vals.data)


def pixel_centres(transform, rr, cc):
    return transform * (cc + .5, rr + .5)


def independent_edges(nodes):
    result = set()
    for a, b in ((nodes[:-1], nodes[1:]), (nodes[:, :-1], nodes[:, 1:])):
        mask = (a > 0) & (b > 0) & (a != b)
        if mask.any():
            pairs = np.unique(np.sort(np.column_stack((a[mask], b[mask])), axis=1), axis=0)
            result.update((int(a)-1, int(b)-1) for a, b in pairs)
    return sorted(result)


def group_components(labels, edges):
    """Independent Python flood fill over shared-edge candidate fragments."""
    adjacency = [set() for _ in labels]
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    remaining = set(range(len(labels)))
    counts = Counter()
    while remaining:
        start = remaining.pop()
        label = int(labels[start])
        counts[label] += 1
        stack = [start]
        while stack:
            node = stack.pop()
            for neighbor in adjacency[node]:
                if neighbor in remaining and labels[neighbor] == label:
                    remaining.remove(neighbor)
                    stack.append(neighbor)
    return dict(counts)


def check_native_status(status, transform, crs, source):
    mismatches = 0
    for r0 in range(0, status.shape[0], 128):
        rr, cc = np.indices(status[r0:r0+128].shape)
        rr += r0
        x, y = pixel_centres(transform, rr.ravel(), cc.ravel())
        expected = native_values(source, x, y, crs).reshape(rr.shape)
        mismatches += int(np.count_nonzero(expected != status[r0:r0+128]))
    require(mismatches == 0, f'{mismatches} sampled statuses disagree with direct native lookup')
    return {'sample_count': int(status.size), 'mismatches': mismatches,
            'method': 'Direct inverse-affine native-cell lookup at every 20 m centre; no producer imports'}


def weighted_matrix(table, preprocessing, weights):
    """Reconstruct area-weighted transformations independently from saved rows."""
    matrices, names = [], []
    for family, record in preprocessing['families'].items():
        arrays, local_names = [], []
        for key, col in record['columns'].items():
            raw = [row.get(key) for row in table['rows']]
            if col['type'] == 'numeric':
                vals = np.asarray([np.nan if v is None or v == '' else float(v) for v in raw])
                missing = ~np.isfinite(vals)
                if missing.all():
                    require(col['status'] == 'dropped_all_missing', 'All-missing column retained')
                    continue
                if missing.any():
                    order = np.argsort(vals[~missing], kind='stable')
                    observed, w = vals[~missing][order], weights[~missing][order]
                    median = observed[np.flatnonzero(np.cumsum(w) >= w.sum()/2)[0]]
                    close(col['imputation_median'], median, key+' weighted imputation')
                    vals[missing] = median
                mean = np.sum(vals*weights)/weights.sum()
                std = np.sqrt(np.sum(weights*(vals-mean)**2)/weights.sum())
                close(col['mean'], mean, key+' weighted mean')
                close(col['population_std'], std, key+' weighted standard deviation')
                if std > 1e-12:
                    require(col['status'] == 'retained', 'Variable attribute dropped')
                    arrays.append((vals-mean)/std)
                    local_names.append(key)
                else:
                    require(col['status'] == 'dropped_constant', 'Constant attribute retained')
                if missing.any():
                    indicator = missing.astype(float)
                    arrays.append(indicator - np.sum(indicator*weights)/weights.sum())
                    local_names.append(key+'__missing')
            else:
                values = ['UNKNOWN' if v is None or v == '' else str(v) for v in raw]
                categories = sorted(set(values))
                require(categories == col['categories'], key+' category encoding mismatch')
                if len(categories) > 1:
                    for category in categories:
                        vals = np.asarray([v == category for v in values], float)
                        arrays.append(vals-np.sum(vals*weights)/weights.sum())
                        local_names.append(key+'='+json.dumps(category))
        if not arrays:
            require(record['status'] == 'dropped_no_variable_evidence', 'Empty family retained')
            continue
        require(record['status'] == 'retained', 'Variable family dropped')
        block = np.column_stack(arrays)
        close(np.average(block, weights=weights, axis=0), 0, 'Weighted centring')
        divisor = np.sqrt(np.sum(np.sum(block**2*weights[:, None], axis=0)/weights.sum()))
        close(record['family_divisor'], divisor, family+' weighted family balancing')
        require(record['output_features'] == local_names, family+' feature ordering')
        matrices.append(block/divisor)
        names.extend(local_names)
    result = np.column_stack(matrices) if matrices else np.empty((len(weights), 0))
    require(names == preprocessing['feature_names'], 'Feature matrix ordering mismatch')
    require(result.shape[1] == preprocessing['dimension_count'], 'Feature dimension mismatch')
    return result


def verify_merges(model, matrix, weights, edges, geographic):
    """Replay every recorded Ward step and independently check its greedy choice."""
    checked = 0
    visited = []
    for history in model.get('feature_merge_history', []):
        global_ids = history['node_indices']
        visited.extend(global_ids)
        require(all(geographic[i] == history['geographic_group_id'] for i in global_ids),
                'Ward component includes another geographic group')
        index = {value: i for i, value in enumerate(global_ids)}
        active = {i: [value] for i, value in enumerate(global_ids)}
        adjacency = set((index[a], index[b]) for a, b in edges if a in index and b in index)
        for step in history['merges']:
            a, b = step['left'], step['right']
            require(a in active and b in active, 'Ward merge reuses an inactive group')
            require(tuple(sorted((a, b))) in adjacency, 'Ward merge crosses an excluded/uncertain gap')

            def cost(left, right):
                ia, ib = active[left], active[right]
                ma, mb = weights[ia].sum(), weights[ib].sum()
                ca = np.average(matrix[ia], weights=weights[ia], axis=0)
                cb = np.average(matrix[ib], weights=weights[ib], axis=0)
                return ma*mb/(ma+mb)*np.sum((ca-cb)**2)

            expected = cost(a, b)
            close(step['delta_sse'], expected, 'Recorded Ward merge cost', atol=1e-10)
            minimum = min(cost(left, right) for left, right in adjacency)
            close(expected, minimum, 'Ward did not choose the least-cost eligible merge', atol=1e-10)
            members = active.pop(a)+active.pop(b)
            new = step['merged']
            require(new not in active, 'Ward reused an active ID')
            active[new] = members
            close(step['area_km2'], weights[members].sum(), 'Ward merged area')
            require(step['fragment_count'] == len(members), 'Ward member count')
            next_edges = set()
            for left, right in adjacency:
                left = new if left in (a, b) else left
                right = new if right in (a, b) else right
                if left != right:
                    next_edges.add(tuple(sorted((left, right))))
            adjacency = next_edges
            checked += 1
        require(len(active) == history['requested_feature_groups'], 'Ward stopped at wrong group count')
        fitted = model['models']['two_stage']['labels']
        expected_members = {frozenset(values) for values in active.values()}
        final_labels = set(fitted[i] for i in global_ids)
        actual_members = {frozenset(i for i in global_ids if fitted[i] == label) for label in final_labels}
        require(expected_members == actual_members, 'Final labels differ from merge history')
    require(sorted(visited) == list(range(len(weights))), 'Merge history does not partition candidate rows')
    return checked


def verify_technology(run, technology, raster_sources):
    folder = run / technology
    table = read(folder/'location_table.json')
    rows, meta = table['rows'], table['metadata']
    require(meta.get('scoring_enabled') is False and meta.get('ranking_enabled') is False,
            technology + ': scores/ranks must remain disabled')
    require(meta.get('public_sources_only') is True, technology + ': public-data provenance missing')
    with rasterio.open(folder/'node_labels.tif') as ds:
        nodes, transform, crs = ds.read(1), ds.transform, ds.crs
    with rasterio.open(folder/'status.tif') as ds:
        require((ds.transform, ds.crs, ds.shape) == (transform, crs, nodes.shape),
                technology + ': status/node grids differ')
        status = ds.read(1)
    require(crs.to_epsg() == 26917, 'Unexpected projected pilot CRS')
    close([transform.a, transform.e, transform.b, transform.d], [20, -20, 0, 0], '20 m lattice')
    require(np.isin(status, [1, 2, 3]).all(), 'Unknown status code')
    require(np.array_equal(nodes > 0, status == 3), 'Candidate mask does not match status 3 exactly')
    n = len(rows)
    require(np.array_equal(np.unique(nodes[nodes > 0]), np.arange(1, n+1)), 'Node raster IDs do not match row order')
    require(len({r['cell_id'] for r in rows}) == n, 'Duplicate fragment IDs')
    counts = np.bincount(nodes.ravel(), minlength=n+1)[1:]
    area = counts * .0004
    close([r['area_km2'] for r in rows], area, 'Fragment area from retained pixels')
    close([r['fragment_area_km2'] for r in rows], area, 'Explicit fragment area')
    require(all(int(r['pixel_count']) == int(c) for r, c in zip(rows, counts)), 'Pixel counts differ')
    status_check = check_native_status(status, transform, crs, ROOT/meta['status_source'])
    geojson = read(folder/'cells.geojson')['features']
    require(len(geojson) == n, 'Fragment geometry count differs')
    to_projected = Transformer.from_crs(4326, crs, always_xy=True)
    geometries = []
    for i, (row, feature) in enumerate(zip(rows, geojson)):
        require(feature['properties']['cell_id'] == row['cell_id'], 'Geometry/row ordering differs')
        original_geometry = shape(feature['geometry'])
        require(original_geometry.is_valid, 'Invalid exported fragment geometry')
        geom = shapely.transform(original_geometry, to_projected.transform, interleaved=False)
        require(not geom.is_empty and geom.is_valid, 'Invalid fragment geometry')
        close(geom.area/1e6, area[i], 'Exported fragment area', atol=2e-9)
        point = shapely.Point(row['easting_m'], row['northing_m'])
        require(geom.buffer(.00001).covers(point), 'Representative coordinate outside candidate fragment')
        rr = int(row.get('parent_row', row.get('row')))
        cc = int(row.get('parent_col', row.get('col')))
        x0, y1 = transform * (cc*50, rr*50)
        parent = box(x0, y1-1000, x0+1000, y1)
        require(geom.difference(parent.buffer(.00001)).area < 1e-4, 'Fragment leaves its parent cell')
        geometries.append(geom)
    if n:
        reconstructed = rasterize([(g, i+1) for i, g in enumerate(geometries)], out_shape=nodes.shape,
                                  transform=transform, dtype='int32', fill=0, all_touched=False)
        require(np.array_equal(reconstructed, nodes), 'Exported geometries do not reproduce node pixels')
        pieces = Counter(int(value) for _, value in shapes(nodes, mask=nodes > 0, transform=transform,
                                                         connectivity=4))
        require(all(pieces[i+1] == 1 for i in range(n)), 'A fragment crosses disconnected eligible patches')
    parent_data = read(folder/'parent_summary.json')
    parent_rows = parent_data['rows']
    require(len(parent_rows) == nodes.size//2500, 'Missing parent summaries')
    for parent in parent_rows:
        r, c = parent['row'], parent['col']
        part = status[r*50:(r+1)*50, c*50:(c+1)*50]
        require(parent['cell_id'] == f"{meta.get('node_prefix','WD')}-R{r:03d}-C{c:03d}", 'Parent identifier mismatch')
        for code, name in [(1, 'excluded'), (2, 'uncertain'), (3, 'potential')]:
            expected = np.count_nonzero(part == code)/2500
            close(parent[name+'_fraction'], expected, 'Parent '+name+' fraction')
            close(parent[name+'_area_km2'], expected, 'Parent '+name+' area')
        actual_count = len(np.unique(nodes[r*50:(r+1)*50, c*50:(c+1)*50])) - int(np.any(part != 3))
        require(parent['node_count'] == actual_count, 'Parent candidate-fragment count')
    model = read(folder/'clustering.json')
    edges = independent_edges(nodes)
    assignments = {}
    model_components = {}
    for name in ['geographic', 'two_stage']:
        labels = np.asarray(model['models'][name]['labels'], dtype=int)
        require(len(labels) == n and np.all(labels > 0), name + ': missing candidate assignment')
        components = group_components(labels, edges)
        if name == 'two_stage':
            require(all(count == 1 for count in components.values()), name + ': disconnected cluster')
        model_components[name] = components
        assignments[name] = labels
        summaries = model['cluster_summaries'][name]
        require({s['cluster_id'] for s in summaries} == set(labels), 'Cluster summaries omit labels')
        for summary in summaries:
            ids = np.flatnonzero(labels == summary['cluster_id'])
            close(summary['area_km2'], area[ids].sum(), 'Group eligible-area summary')
            require(summary['node_count'] == len(ids), 'Group fragment count summary')
            require(summary['n_components'] == components[summary['cluster_id']], 'Group connected-piece summary')
            for key, actual in summary['means'].items():
                vals = np.asarray([np.nan if rows[i].get(key) is None else rows[i][key] for i in ids], float)
                valid = np.isfinite(vals)
                expected = np.sum(vals[valid]*area[ids][valid])/area[ids][valid].sum() if valid.any() else np.nan
                close(np.nan if actual is None else actual, expected, 'Group area-weighted '+key+' mean')
    for label in np.unique(assignments['two_stage']):
        require(len(np.unique(assignments['geographic'][assignments['two_stage'] == label])) == 1,
                'Feature group crosses a geographic-group boundary')
    zone_features = read(folder/'clusters.geojson')['features']
    expected_zones = sum(len(np.unique(a)) for a in assignments.values())
    require(len(zone_features) == expected_zones, 'Unexpected exported zone count')
    seen = set()
    for feature in zone_features:
        prop = feature['properties']
        name, label = prop['model_id'], int(prop['cluster_id'])
        require(name in assignments and (name, label) not in seen, 'Duplicate/unknown zone')
        seen.add((name, label))
        members = np.flatnonzero(assignments[name] == label)
        require(len(members) > 0, 'Empty displayed zone')
        expected = shapely.union_all([geometries[i] for i in members])
        original_geometry = shape(feature['geometry'])
        require(original_geometry.is_valid, 'Invalid exported zone geometry')
        actual = shapely.transform(original_geometry, to_projected.transform, interleaved=False)
        # Inverse projection of shared geographic vertices can introduce sub-mm
        # self-intersections. Normalize only the comparison to a 1 mm lattice,
        # four orders of magnitude finer than the 20 m analytical pixels.
        repaired = shapely.make_valid(actual)
        require(abs(repaired.area-actual.area) < .001, 'Substantive inverse-projection topology change')
        actual = shapely.set_precision(repaired, .001)
        expected = shapely.set_precision(shapely.make_valid(expected), .001)
        require(actual.is_valid, 'Invalid comparison zone geometry')
        require(actual.symmetric_difference(expected).area < .05, 'Zone adds gaps or loses eligible land')
    direct_statistics = {}
    replayed_merges = 0
    if n:
        matrix = weighted_matrix(table, model['preprocessing'], area)
        replayed_merges = verify_merges(model, matrix, area, edges, assignments['geographic'])
        rr, cc = np.nonzero(nodes)
        x, y = pixel_centres(transform, rr, cc)
        ids = nodes[rr, cc]
        for source, key, tolerance in [('wind', 'wind_mean_mps', 2e-6),
                                        ('slope', 'slope_mean_deg', 2e-6),
                                        ('solar', 'solar_ghi_kwh_m2_day', 2e-6)]:
            if not all(key in row for row in rows):
                continue
            vals = native_values(ROOT/raster_sources[source]['raster'], x, y, crs)
            expected = np.bincount(ids, weights=vals, minlength=n+1)[1:] / counts
            actual = np.asarray([row[key] for row in rows])
            error = np.abs(expected-actual)
            close(actual, expected, 'Direct-native masked '+source+' means', atol=tolerance, rtol=1e-7)
            direct_statistics[source] = {'nodes_checked': n, 'sample_points': len(ids),
                                        'maximum_absolute_error': float(error.max()),
                                        'absolute_tolerance': tolerance}
    return {'passed': True, 'candidate_fragments': n, 'candidate_area_km2': float(area.sum()),
            'candidate_samples': int(counts.sum()),
            'status_sample_counts': {str(c): int(np.count_nonzero(status == c)) for c in [1, 2, 3]},
            'direct_native_status_check': status_check,
            'shared_edge_pairs': len(edges),
            'group_counts': {key: len(np.unique(vals)) for key, vals in assignments.items()},
            'group_spatial_components': model_components,
            'all_fragments_and_feature_groups_connected': True,
            'feature_groups_nested_in_geographic': True,
            'all_geometries_match_retained_samples': True,
            'zone_inverse_projection_comparison_precision_m': .001,
            'ward_merges_independently_replayed': replayed_merges,
            'area_weighted_scaling_and_summary_means_verified': bool(n),
            'retained_footprint_context': {
                'interpretation': 'Residual overlaps expose source-resolution/edge differences; this audit does not clear them.',
                'mapped_overlap_area_km2': {
                    key: float(sum(row.get(key, 0)*row['area_km2'] for row in rows))
                    for key in ['water_fraction', 'built_up_fraction', 'wetlands_fraction',
                                'protected_fraction', 'building_footprint_fraction', 'lc_developed_fraction']},
                'mapped_road_length_km': float(sum(row.get('road_length_km', 0) for row in rows))},
            'native_masked_statistics': direct_statistics}


def verify(run):
    started = time.monotonic()
    manifest = read(run/'source_manifest.json')
    fingerprints = []
    for name, record in manifest['inputs'].items():
        path = Path(name) if Path(name).is_absolute() else ROOT/name
        require(sha(path) == record['sha256'], 'Source changed: '+name)
        fingerprints.append(name)
    raster_manifest = manifest.get('raster_manifest', 'data/screening/manifests/rasters.json')
    require(raster_manifest in manifest['inputs'], 'Selected raster manifest was not fingerprinted')
    raster_sources = read(ROOT/raster_manifest)['layers']
    technologies = {tech: verify_technology(run, tech, raster_sources) for tech in ['wind', 'solar']}
    protection = manifest.get('map_protection_before')
    require(protection == manifest.get('map_protection_after'), 'Main map protection fingerprints differ')
    require(protection and protection.get('unchanged') is True, 'Main map protection was not recorded')
    protected_record = read(ROOT/protection['baseline'])
    protected_files = protected_record.get('files', protected_record)
    for name, expected in protected_files.items():
        require(sha(ROOT/name) == expected, 'Protected main-map input/output changed: '+name)
    result = {'passed': True, 'created_utc': datetime.now(timezone.utc).isoformat(),
              'input_files_verified': len(fingerprints), 'technologies': technologies,
              'main_map_producer_protection_records_equal': True,
              'protected_main_map_files_independently_verified': len(protected_files),
              'elapsed_seconds': time.monotonic()-started,
              'scope': ['Full candidate/uncertain/excluded partition on the analysis lattice',
                        'All retained fragment areas, native resource means and source statuses',
                        'All fragment and cluster geometry, shared-edge connectivity and stage nesting'],
              'limitations': ['20 m analysis samples retain the native source limits; actual screening grids are recorded in each location table and do not establish exact 20 m clearance.',
                              'Public input completeness, permissions, receptors and engineering viability require later review.',
                              'This verifies saved calculations, not the scientific optimality of the chosen grouping parameters.']}
    (run/'independent_verification.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    print(json.dumps({'passed': True, 'input_files_verified': len(fingerprints),
                      'protected_main_map_files': len(protected_files),
                      'technologies': {tech: {key: values[key] for key in
                          ['candidate_fragments', 'candidate_area_km2', 'group_counts',
                           'ward_merges_independently_replayed']}
                          for tech, values in technologies.items()}}, indent=2))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True)
    verify(parser.parse_args().run.resolve())
