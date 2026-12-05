"""Two-stage, area-weighted clustering of screened fragments; no suitability score."""
from __future__ import annotations

import argparse
import csv
import heapq
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cluster_locations import (np, KMeans, threadpool_limits, adjusted_rand_score,
                               csr_matrix, connected_components, column_definitions)
import rasterio
import shapely
from shapely.geometry import shape, mapping
from shapely.ops import transform as project
from pyproj import Transformer


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n')


def canonical(labels):
    order = sorted(np.unique(labels), key=lambda k: int(np.flatnonzero(labels == k)[0]))
    remap = {old: j + 1 for j, old in enumerate(order)}
    return np.asarray([remap[v] for v in labels], dtype=int)


def export_tables(folder, table, result):
    rows = table['rows']
    keys = ['geographic_group_id', 'feature_group_id'] + [c['key'] for c in table['columns']]
    with (folder/'Location Clusters.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=keys, extrasaction='ignore')
        writer.writeheader()
        for i, row in enumerate(rows):
            writer.writerow(dict(row, geographic_group_id=result['models']['geographic']['labels'][i],
                                 feature_group_id=result['models']['two_stage']['labels'][i]))
    with (folder/'Cluster Summary.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['stage','cluster_id','geographic_group_id','node_count',
                                              'area_km2','n_components','representative_cell_id'])
        writer.writeheader()
        for stage, summaries_ in result['cluster_summaries'].items():
            for s in summaries_:
                writer.writerow({k: stage if k == 'stage' else s[k] for k in writer.fieldnames})


def graph_from_raster(labels, count):
    pairs = []
    for a, b in [(labels[:, :-1], labels[:, 1:]), (labels[:-1], labels[1:])]:
        keep = (a > 0) & (b > 0) & (a != b)
        if keep.any():
            pairs.append(np.sort(np.column_stack([a[keep] - 1, b[keep] - 1]), axis=1))
    edges = np.unique(np.concatenate(pairs), axis=0) if pairs else np.empty((0, 2), dtype=int)
    if len(edges):
        rr, cc = np.r_[edges[:, 0], edges[:, 1]], np.r_[edges[:, 1], edges[:, 0]]
        return csr_matrix((np.ones(len(rr), dtype=np.uint8), (rr, cc)), shape=(count, count))
    return csr_matrix((count, count), dtype=np.uint8)


def weighted_features(table, weights):
    """Fit scaling to retained candidate area only, preserving unknown categories."""
    rows, definitions = table['rows'], column_definitions(table)
    blocks, names, records = [], [], {}
    for family, keys in table['feature_groups'].items():
        arrays, local_names, columns = [], [], {}
        for key in keys:
            kind = definitions[key].get('type', 'numeric')
            raw = [r.get(key) for r in rows]
            if kind in {'number', 'numeric', 'float', 'integer', 'int', 'float64', 'int64'}:
                v = np.asarray([np.nan if x is None or x == '' else float(x) for x in raw])
                missing = ~np.isfinite(v)
                rec = {'type': 'numeric', 'missing_count': int(missing.sum())}
                if missing.all():
                    rec['status'] = 'dropped_all_missing'
                    columns[key] = rec
                    continue
                observed, obs_w = v[~missing], weights[~missing]
                order = np.argsort(observed, kind='stable')
                median = float(observed[order][np.searchsorted(np.cumsum(obs_w[order]), obs_w.sum()/2)])
                v[missing] = median
                mean = float(np.average(v, weights=weights))
                std = float(np.sqrt(np.average((v - mean)**2, weights=weights)))
                rec.update(mean=mean, population_std=std,
                           imputation_median=median if missing.any() else None,
                           status='retained' if std > 1e-12 else 'dropped_constant')
                if std > 1e-12:
                    arrays.append((v - mean)/std)
                    local_names.append(key)
                if missing.any():
                    indicator = missing.astype(float)
                    arrays.append(indicator - np.average(indicator, weights=weights))
                    local_names.append(key + '__missing')
                columns[key] = rec
            else:
                vals = ['UNKNOWN' if v is None or v == '' else str(v) for v in raw]
                cats = sorted(set(vals))
                columns[key] = {'type': 'categorical', 'categories': cats,
                                'status': 'retained' if len(cats) > 1 else 'dropped_constant',
                                'encoding': 'area-centred one-hot; no numeric class order'}
                if len(cats) > 1:
                    for cat in cats:
                        a = np.asarray([v == cat for v in vals], dtype=float)
                        arrays.append(a - np.average(a, weights=weights))
                        local_names.append(key + '=' + json.dumps(cat))
        if not arrays:
            records[family] = {'status': 'dropped_no_variable_evidence', 'columns': columns}
            continue
        block = np.column_stack(arrays)
        variance = float(np.average(block**2, axis=0, weights=weights).sum())
        divisor = float(np.sqrt(variance))
        blocks.append(block/divisor)
        names.extend(local_names)
        records[family] = {'status': 'retained', 'columns': columns,
                           'output_features': local_names, 'family_divisor': divisor,
                           'balanced_area_weighted_total_variance': 1.0}
    matrix = np.column_stack(blocks) if blocks else np.empty((len(rows), 0))
    return matrix, {'population': 'Only status-3 fragments for this technology',
                    'weight': 'retained fragment area in km2', 'feature_names': names,
                    'dimension_count': matrix.shape[1], 'families': records,
                    'coordinates': 'Used only in geographic stage; absent from feature distance',
                    'family_influence': 'Equal area-weighted total variance per retained family',
                    'raw_values_changed': False}


def weighted_ward(x, weights, graph, k):
    """Exact greedy Ward SSE increases on a connected graph, using area as mass."""
    n = len(x)
    if n == 0 or not 1 <= k <= n:
        raise ValueError('Invalid Ward group count')
    if connected_components(graph, directed=False, return_labels=False) != 1:
        raise ValueError('Ward must receive one connected component; never bridge gaps')
    active = set(range(n))
    mass = {i: float(weights[i]) for i in active}
    centre = {i: x[i].copy() for i in active}
    members = {i: [i] for i in active}
    neighbours = {i: set(graph[i].indices.tolist()) for i in active}
    heap, history = [], []

    def cost(a, b):
        return float(mass[a]*mass[b]/(mass[a]+mass[b])*np.sum((centre[a]-centre[b])**2))

    for a in range(n):
        for b in neighbours[a]:
            if a < b:
                heapq.heappush(heap, (cost(a, b), a, b))
    next_id = n
    while len(active) > k:
        if not heap:
            raise ValueError('No eligible connected merge remains')
        delta, a, b = heapq.heappop(heap)
        if a not in active or b not in active:
            continue
        c = next_id
        next_id += 1
        mass[c] = mass[a] + mass[b]
        centre[c] = (mass[a]*centre[a] + mass[b]*centre[b])/mass[c]
        members[c] = members[a] + members[b]
        neighbours[c] = (neighbours[a] | neighbours[b]) - {a, b}
        history.append({'left': a, 'right': b, 'merged': c, 'delta_sse': delta,
                        'area_km2': mass[c], 'fragment_count': len(members[c])})
        active.difference_update([a, b])
        active.add(c)
        for other in neighbours[c]:
            neighbours[other].difference_update([a, b])
            neighbours[other].add(c)
            heapq.heappush(heap, (cost(other, c), other, c))
    out = np.empty(n, dtype=int)
    for j, c in enumerate(sorted(active, key=lambda c: min(members[c]))):
        out[members[c]] = j + 1
    return out, history


def feature_partition(x, weights, graph, geographic, max_subgroups=2, min_fragments=4):
    labels = np.zeros(len(x), dtype=int)
    runs, next_label = [], 1
    for g in sorted(np.unique(geographic)):
        ix = np.flatnonzero(geographic == g)
        _, pieces = connected_components(graph[ix][:, ix], directed=False)
        for component in sorted(np.unique(pieces)):
            ids = ix[pieces == component]
            k = min(max_subgroups, len(ids)) if len(ids) >= min_fragments and x.shape[1] else 1
            local, history = weighted_ward(x[ids], weights[ids], graph[ids][:, ids], k)
            labels[ids] = local + next_label - 1
            runs.append({'geographic_group_id': int(g), 'node_indices': ids.tolist(),
                         'requested_feature_groups': k, 'merges': history})
            next_label += k
    return canonical(labels), runs


def geographic_partition(rows, weights, groups=10, seed=17):
    xy = np.asarray([[r['easting_m'], r['northing_m']] for r in rows], dtype=float)/1000
    xy -= np.average(xy, axis=0, weights=weights)
    unique = len(np.unique(xy, axis=0))
    k = min(groups, len(rows), unique)
    with threadpool_limits(limits=1):
        model = KMeans(n_clusters=k, random_state=seed, n_init=20, max_iter=500,
                       algorithm='lloyd').fit(xy, sample_weight=weights)
    return canonical(model.labels_)


def summaries(table, matrix, weights, labels, graph, geographic):
    rows, definitions = table['rows'], column_definitions(table)
    numeric = [key for keys in table['feature_groups'].values() for key in keys
               if definitions[key].get('type', 'numeric') in {'number','numeric','float','int','integer'}]
    result = []
    for g in sorted(np.unique(labels)):
        ids = np.flatnonzero(labels == g)
        means = {}
        for key in numeric:
            values = np.array([np.nan if rows[i].get(key) is None else float(rows[i][key]) for i in ids])
            valid = np.isfinite(values)
            means[key] = float(np.average(values[valid], weights=weights[ids][valid])) if valid.any() else None
        if matrix.shape[1]:
            centroid = np.average(matrix[ids], axis=0, weights=weights[ids])
            rep = ids[int(np.argmin(np.sum((matrix[ids]-centroid)**2, axis=1)))]
        else:
            rep = ids[int(np.argmax(weights[ids]))]
        parent_groups = np.unique(geographic[ids])
        result.append({'cluster_id': int(g), 'node_count': len(ids), 'cell_count': len(ids),
                       'area_km2': float(weights[ids].sum()),
                       'n_components': int(connected_components(graph[ids][:, ids], directed=False, return_labels=False)),
                       'geographic_group_id': int(parent_groups[0]) if len(parent_groups) == 1 else None,
                       'means': means, 'representative_cell_id': rows[rep]['cell_id'],
                       'representative_row_index': int(rep)})
    return result


def run_technology(folder, groups=10, subgroups=2, min_fragments=4, seed=17):
    table = json.loads((folder/'location_table.json').read_text())
    rows, tech = table['rows'], folder.name
    settings = {'geographic_groups_requested': groups, 'coordinate_seed': seed, 'coordinate_n_init': 20,
                'feature_subgroups_per_connected_patch': subgroups,
                'minimum_fragments_for_feature_split': min_fragments,
                'coordinate_stage': 'Area-weighted K-means on projected easting/northing only',
                'feature_stage': 'Area-weighted Ward within each geographic group and connected eligible patch',
                'connectivity': 'Positive-length shared 20 m pixel edges; no diagonal or gap bridging',
                'counts_are': 'Illustrative test settings, not an optimal number of REZs'}
    result = {'metadata': {'technology': tech, 'settings': settings, 'candidate_count': len(rows),
                           'scoring_enabled': False, 'ranking_enabled': False,
                           'meaning': 'Potential under saved regional screen; no project approval'},
              'models': {}, 'cluster_summaries': {}, 'diagnostics': {}}
    if not rows:
        for model in ['geographic', 'two_stage']:
            result['models'][model] = {'labels': []}
            result['cluster_summaries'][model] = []
        result['preprocessing'] = {'status': 'not_fitted_no_candidate_land'}
        result['diagnostics'] = {'geographic_group_count': 0, 'feature_group_count': 0,
                                 'connected_component_count': 0, 'largest_patch_km2': 0,
                                 'candidate_area_km2': 0, 'status': 'No status-3 land; uncertainty not relaxed'}
        write(folder/'clustering.json', result)
        write(folder/'clusters.geojson', {'type': 'FeatureCollection', 'features': []})
        export_tables(folder, table, result)
        return result
    weights = np.asarray([r['area_km2'] for r in rows], dtype=float)
    if not np.isfinite(weights).all() or (weights <= 0).any():
        raise ValueError('All candidate fragments need positive finite areas')
    with rasterio.open(folder/'node_labels.tif') as ds:
        grid = ds.read(1)
    graph = graph_from_raster(grid, len(rows))
    n_components, components = connected_components(graph, directed=False)
    x, prep = weighted_features(table, weights)
    geographic = geographic_partition(rows, weights, groups, seed)
    labels, history = feature_partition(x, weights, graph, geographic, subgroups, min_fragments)
    # A controlled comparison isolates the effect of the initial geographic boundaries.
    direct, _ = feature_partition(x, weights, graph, np.ones(len(rows), dtype=int), subgroups, min_fragments)
    variations = []
    for test_k in sorted({max(1, groups//2), groups+5} - {groups}):
        g = geographic_partition(rows, weights, test_k, seed)
        f, _ = feature_partition(x, weights, graph, g, subgroups, min_fragments)
        variations.append({'geographic_groups_requested': test_k,
                           'feature_groups': int(len(np.unique(f))),
                           'adjusted_rand_vs_primary': float(adjusted_rand_score(labels, f))})
    result['preprocessing'] = prep
    result['metadata'].update(candidate_area_km2=float(weights.sum()), component_count=int(n_components))
    for name, values in [('geographic', geographic), ('two_stage', labels)]:
        result['models'][name] = {'labels': values.tolist()}
        result['cluster_summaries'][name] = summaries(table, x, weights, values, graph, geographic)
    result['feature_merge_history'] = history
    result['diagnostics'] = {'geographic_group_count': int(len(np.unique(geographic))),
                             'feature_group_count': int(len(np.unique(labels))),
                             'connected_component_count': int(n_components),
                             'largest_patch_km2': float(max(weights[components == c].sum() for c in np.unique(components))),
                             'candidate_area_km2': float(weights.sum()),
                             'single_fragment_feature_groups': sum(s['node_count'] == 1 for s in result['cluster_summaries']['two_stage']),
                             'feature_split_patch_count': sum(h['requested_feature_groups'] > 1 for h in history),
                             'comparison': {'without_geographic_first_stage_feature_groups': int(len(np.unique(direct))),
                                            'adjusted_rand_vs_two_stage': float(adjusted_rand_score(labels, direct)),
                                            'meaning': 'Partition agreement, not accuracy or suitability'},
                             'geographic_count_sensitivity': variations}
    # Geometry is the union of retained fragments; never a hull or filled geographic envelope.
    cells = json.loads((folder/'cells.geojson').read_text())['features']
    to_metric = Transformer.from_crs('EPSG:4326', table['metadata']['crs'], always_xy=True)
    to_wgs84 = Transformer.from_crs(table['metadata']['crs'], 'EPSG:4326', always_xy=True)
    by_id = {f['properties']['cell_id']: shapely.set_precision(
        project(to_metric.transform, shape(f['geometry'])), .001) for f in cells}
    geometries = np.asarray([by_id[r['cell_id']] for r in rows], dtype=object)
    features = []
    for name, values in [('geographic', geographic), ('two_stage', labels)]:
        for summary in result['cluster_summaries'][name]:
            ix = np.flatnonzero(values == summary['cluster_id'])
            # Union in the analysis CRS. Unioning projected grid edges in WGS84
            # can create small slivers where round-trip line segments intersect.
            geom = project(to_wgs84.transform, shapely.union_all(geometries[ix]))
            features.append({'type': 'Feature', 'geometry': mapping(geom),
                             'properties': dict(summary, technology=tech, model_id=name)})
    write(folder/'clustering.json', result)
    write(folder/'clusters.geojson', {'type': 'FeatureCollection', 'features': features})
    export_tables(folder, table, result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--geographic-groups', type=int, default=10)
    p.add_argument('--feature-subgroups', type=int, default=2)
    p.add_argument('--minimum-fragments', type=int, default=4)
    a = p.parse_args()
    if min(a.geographic_groups, a.feature_subgroups, a.minimum_fragments) < 1:
        raise ValueError('Group parameters must be positive')
    for tech in ['wind', 'solar']:
        r = run_technology(a.run/tech, a.geographic_groups, a.feature_subgroups, a.minimum_fragments)
        print(tech, json.dumps(r['diagnostics']), flush=True)


if __name__ == '__main__':
    main()
