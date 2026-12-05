"""Independent offline integrity and geometry audit of the clustering prototype.

Does not import the table producer or clustering implementation. It checks the
saved evidence, sampled native geometry/raster values, all row assignments and
every displayed cluster footprint. This is not a feasibility certification.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time

import geopandas as gpd
import numpy as np
from pyproj import Transformer
import rasterio
from rasterio.windows import Window
import shapely
from shapely.geometry import box, shape
from shapely.ops import transform as project

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / 'outputs/clustering/2026-11-25-wellington-dufferin-01'


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def close(actual, expected, label, atol=1e-8, rtol=1e-8):
    require(np.allclose(actual, expected, atol=atol, rtol=rtol, equal_nan=True),
            f'{label}: actual={actual!r}, expected={expected!r}')


def native_stats(path, cell, value_groups=None):
    """Independent reference from intersecting original pixel rectangles.

    Production raster aggregation is approximate. This reference intersects a
    densified cell boundary with native pixels rather than invoking reproject.
    Source-coordinate pixel areas are used; within one 1 km geographic cell the
    difference from geodesic weighting is negligible for this consistency test.
    """
    with rasterio.open(path) as ds:
        tr = Transformer.from_crs('EPSG:26917', ds.crs, always_xy=True)
        geom = project(tr.transform, shapely.segmentize(cell, 100))
        inv = ~ds.transform
        xy = [inv * (x, y) for x, y in [(geom.bounds[0], geom.bounds[1]),
                                       (geom.bounds[2], geom.bounds[3])]]
        c0 = max(0, math.floor(min(x[0] for x in xy)) - 1)
        c1 = min(ds.width, math.ceil(max(x[0] for x in xy)) + 1)
        r0 = max(0, math.floor(min(x[1] for x in xy)) - 1)
        r1 = min(ds.height, math.ceil(max(x[1] for x in xy)) + 1)
        arr = ds.read(1, window=Window(c0, r0, c1-c0, r1-r0), masked=True)
        rr, cc = np.indices(arr.shape); rr += r0; cc += c0
        x0, y0 = ds.transform * (cc, rr)
        x1, y1 = ds.transform * (cc+1, rr+1)
        pixels = shapely.box(np.minimum(x0, x1), np.minimum(y0, y1),
                            np.maximum(x0, x1), np.maximum(y0, y1))
        weights = shapely.area(shapely.intersection(pixels, geom))
        valid = (~np.ma.getmaskarray(arr)) & np.isfinite(arr.data) & (weights > 0)
        total = float(weights[valid].sum())
        require(total > 0, 'No native coverage for sampled cell')
        coverage = total / geom.area
        require(coverage > .99999, 'Sampled native source does not fully cover cell')
        if value_groups:
            return {key: float(weights[valid & predicate(arr.data)].sum()/total)
                    for key, predicate in value_groups.items()}
        return {'mean': float((weights[valid]*arr.data[valid]).sum()/total),
                'min': float(arr.data[valid].min()), 'max': float(arr.data[valid].max()),
                'pixels': int(valid.sum()), 'coverage': coverage}


def component_counts(labels, rows):
    """Four-neighbour flood fill, independent of scipy's graph functions."""
    lookup = {(r['row'], r['col']): i for i, r in enumerate(rows)}
    remaining = set(range(len(rows))); counts = {}
    while remaining:
        start = remaining.pop(); lab = int(labels[start]); counts[lab] = counts.get(lab, 0)+1
        stack = [start]
        while stack:
            i = stack.pop(); r, c = rows[i]['row'], rows[i]['col']
            for rc in ((r-1,c), (r+1,c), (r,c-1), (r,c+1)):
                j = lookup.get(rc)
                if j in remaining and labels[j] == lab:
                    remaining.remove(j); stack.append(j)
    return counts


def adjusted_rand(a, b):
    """Combinatorial adjusted Rand index, without sklearn metric imports."""
    _, ai = np.unique(a, return_inverse=True)
    _, bi = np.unique(b, return_inverse=True)
    table = np.zeros((int(ai.max())+1, int(bi.max())+1), dtype=np.int64)
    np.add.at(table, (ai, bi), 1)
    choose2 = lambda x: np.asarray(x, dtype=np.float64)*(np.asarray(x, dtype=np.float64)-1)/2
    observed = choose2(table).sum()
    sa, sb = choose2(table.sum(axis=1)).sum(), choose2(table.sum(axis=0)).sum()
    expected = sa*sb/choose2(len(a))
    maximum = (sa+sb)/2
    return 1.0 if maximum == expected else float((observed-expected)/(maximum-expected))


def independent_matrix(table, preprocess):
    """Reconstruct and audit the declared transforms without producer imports."""
    arrays = []
    for family, rec in preprocess['families'].items():
        if rec['status'] != 'retained':
            continue
        pieces = []
        for key, c in rec['columns'].items():
            if c['status'] != 'retained':
                continue
            values = [r[key] for r in table['rows']]
            if c['type'] == 'numeric':
                a = np.asarray(values, float)
                # The current pilot has no numeric gaps in selected features.
                require(np.isfinite(a).all(), 'Unexpected numeric missingness needs separate audit')
                close(c['mean_after_imputation'], float(a.mean()), key+' mean')
                close(c['population_std'], float(a.std()), key+' std')
                pieces.append((a-a.mean())/a.std())
            else:
                categories = sorted(set(values))
                require(categories == c['categories'], key+' categories changed')
                for category in categories:
                    a = np.asarray([x == category for x in values], float)
                    pieces.append(a-a.mean())
        block = np.column_stack(pieces)
        divisor = np.sqrt(block.var(axis=0).sum())
        close(divisor, rec['family_divisor'], family+' family divisor')
        block /= divisor
        close(block.var(axis=0).sum(), 1, family+' unit variance')
        arrays.append(block)
    result = np.column_stack(arrays)
    require(result.shape == (len(table['rows']), preprocess['dimension_count']), 'Transformed shape mismatch')
    return result


def verify(run):
    started = time.monotonic()
    table = read(run/'location_table.json'); grid = read(run/'grid.json')
    rows = table['rows']; definitions = {c['key']: c for c in table['columns']}
    n = len(rows); checks = []; numerical_failures = []
    require(table['metadata'] == grid, 'Grid metadata disagrees with table')
    require(grid['scoring_enabled'] is False and grid['ranking_enabled'] is False, 'Scoring/ranking scope changed')
    require(grid['public_sources_only'] is True, 'Public source assertion missing')
    require(n == grid['width']*grid['height'] == grid['cell_count'], 'Rows removed from rectangular grid')
    require(len({r['cell_id'] for r in rows}) == n, 'Duplicate cell IDs')
    require(all(set(r) == set(definitions) for r in rows), 'Table schema inconsistency')
    xmin,ymin,xmax,ymax = grid['bounds_projected']; size = grid['cell_size_m']
    cells = []; to_geo = Transformer.from_crs(grid['crs'], 4326, always_xy=True)
    for i, r in enumerate(rows):
        row,col = divmod(i, grid['width'])
        require((r['row'],r['col']) == (row,col), 'Unexpected row order')
        require(r['cell_id'] == f'WD-R{row:03d}-C{col:03d}', 'Unstable cell ID')
        x,y = xmin+(col+.5)*size, ymax-(row+.5)*size
        close([r['easting_m'],r['northing_m']], [x,y], 'Projected centre')
        close([r['longitude'],r['latitude']], to_geo.transform(x,y), 'Geographic centre', atol=2e-11)
        close(r['area_km2'], size**2/1e6, 'Cell area')
        cells.append(box(x-size/2,y-size/2,x+size/2,y+size/2))
    cells = np.asarray(cells, object)
    exported = read(run/'cells.geojson')['features']
    require(len(exported) == n, 'Exported cell count differs')
    to_metric = Transformer.from_crs(4326, grid['crs'], always_xy=True)
    for i, feature in enumerate(exported):
        require(feature['properties']['cell_id'] == rows[i]['cell_id'], 'Exported cell order differs')
        geom = project(to_metric.transform, shape(feature['geometry']))
        require(geom.is_valid, 'Invalid exported cell')
        require(geom.symmetric_difference(cells[i]).area < .02, 'Cell polygon geometry changed')
    close(shapely.union_all(cells).area, n*size**2, 'Full grid has gaps/overlaps', atol=.1)
    checks.append('Every cell ID, centre, area and exported polygon covers the complete rectangular grid')

    csv_rows = list(csv.DictReader((run/'Location Table.csv').open(newline='', encoding='utf-8-sig')))
    require(len(csv_rows) == n, 'CSV row count differs')
    for a,b in zip(rows,csv_rows):
        require(set(a)==set(b), 'CSV schema differs')
        for key,value in a.items():
            if isinstance(value,(int,float)):
                close(float(b[key]),value,'CSV '+key,atol=1e-8,rtol=6e-9)
            else:require(b[key] == (value or ''), 'CSV text changed: '+key)
    dictionary = list(csv.DictReader((run/'Column Dictionary.csv').open(newline='',encoding='utf-8-sig')))
    require([d['key'] for d in dictionary] == list(definitions), 'Column dictionary differs')
    for key in definitions:
        data = [r[key] for r in rows]
        require(sum(v is None for v in data) == definitions[key]['missing_count'], 'Missing count differs')
        if key.endswith('_fraction'):
            require(all(v is None or -1e-9 <= v <= 1+1e-7 for v in data), key+' outside fraction range')
    lc = ['lc_'+k+'_fraction' for k in ('water','developed','forest','wetland','agriculture','shrub_grass_bare','unknown')]
    close([sum(r[k] for k in lc) for r in rows], np.ones(n), 'Land-cover shares', atol=2e-6)
    for tech in ('wind','solar'):
        close([sum(r[f'{tech}_{s}_fraction'] for s in ('excluded','uncertain','potential')) for r in rows],
              np.ones(n), tech+' screening shares', atol=2e-6)
    require(any(r['water_fraction']>.5 for r in rows), 'Water-dominated rows lost')
    require(any(r['built_up_fraction']>.9 for r in rows), 'Developed rows lost')
    require(any(r['wind_unwilling_fraction']>.99 for r in rows), 'Listed municipal rows lost')
    for r in rows:
        present = any(r[k]>0 for k in ('building_footprint_fraction','built_up_fraction','lc_developed_fraction','road_length_km'))
        require(r['development_observation'] == ('Mapped development/infrastructure present' if present else 'No mapped development detected'),
                'Development observation mismatch')
    checks.append('CSV, dictionary, fractions, unknowns and retained water/development/listed-municipality rows agree')

    manifest = read(run/'source_manifest.json'); fingerprints = []
    for name, rec in manifest['inputs'].items():
        path = ROOT/name
        require(path.stat().st_size == rec['bytes'], 'Input byte count differs: '+name)
        actual = sha(path); require(actual == rec['sha256'], 'Input hash changed: '+name)
        fingerprints.append({'path':name,'sha256':actual})
    require(sha(ROOT/'tools/clustering/build_location_table.py') == manifest['builder_sha256'], 'Builder fingerprint changed')
    baseline = read(ROOT/'data/screening/manifests/active_map_baseline.json')
    for name, expected in baseline['files'].items():
        require(sha(ROOT/name) == expected, 'Protected map file changed: '+name)
    checks.append('Every admitted input fingerprint and every active main-map protected file is unchanged')

    rasters = read(ROOT/'data/screening/manifests/rasters.json')['layers']
    # The source's increasing row latitude is exercised explicitly, without ds.sample.
    with rasterio.open(ROOT/rasters['solar']['raster']) as ds:
        require(ds.transform.e > 0, 'Expected documented south-up solar source')
        data = ds.read(1); inv = ~ds.transform
        for r in rows:
            col,row = inv*(r['longitude'],r['latitude']); rr,cc = math.floor(row),math.floor(col)
            require(r['solar_native_pixel'] == f'{rr}:{cc}', 'Solar pixel ID wrong')
            close(r['solar_ghi_kwh_m2_day'],float(data[rr,cc]),'Native annual solar sample',atol=1e-11)
    checks.append('All solar rows and repeated source pixel IDs match native annual band 1 with south-up transform')

    # Fixed examples were selected before reviewing outputs; maximum-building
    # cells add deliberate overlap stress cases, not hand-picked pass examples.
    fixed = [('Orangeville',43.92,-80.10),('Belwood Lake',43.816,-80.322),('Arthur',43.832,-80.54)]
    chosen = {0:'northwest edge',n-1:'southeast edge',n//2:'middle row edge'}
    for name,lat,lon in fixed:
        x,y=to_metric.transform(lon,lat); row,col=int((ymax-y)//size),int((x-xmin)//size)
        require(0<=row<grid['height'] and 0<=col<grid['width'], 'Fixed sample outside pilot')
        chosen[row*grid['width']+col]=name
    for i in np.argsort([r['building_footprint_fraction'] for r in rows])[-2:]:chosen[int(i)]='high-building overlap stress'
    for i in [int(np.argmax([r['water_fraction'] for r in rows])),
              next(i for i,r in enumerate(rows) if r['soil_cli1_dominant_polygon']=='UNKNOWN')]:
        chosen.setdefault(i,'water/unknown-soil stress')
    samples = []; native_errors={'wind_mean_mps':[], 'slope_mean_deg':[], 'landcover_fraction':[], 'screening_fraction':[]}
    predicates = {'water':lambda a:a==20,'developed':lambda a:np.isin(a,[34,35]),
                  'forest':lambda a:np.isin(a,[200,210,220,230]),'wetland':lambda a:np.isin(a,[80,85]),
                  'agriculture':lambda a:(a>=120)&(a<=199),
                  'shrub_grass_bare':lambda a:np.isin(a,[30,50,60,110]),'unknown':lambda a:np.isin(a,[0,10])}
    for i,name in chosen.items():
        r=rows[i]; sample={'cell_id':r['cell_id'],'selection':name,'source_checks':{}}
        for source,key,tolerance in [('wind','wind_mean_mps',.15),('slope','slope_mean_deg',.25)]:
            ref=native_stats(ROOT/rasters[source]['raster'],cells[i])
            error=abs(r[key]-ref['mean']);native_errors[key].append(error)
            require(ref['min']-1e-5<=r[key]<=ref['max']+1e-5,'Average outside native pixel range')
            if error>=tolerance:
                numerical_failures.append(f'{key} native intersection mismatch at {r["cell_id"]}: {error}')
            sample['source_checks'][key]={'observed':r[key],'independent_pixel_intersection_mean':ref['mean'],'absolute_difference':error,'tolerance':tolerance}
        reference=native_stats(ROOT/rasters['crop_cover']['raster'],cells[i],predicates)
        errors={k:abs(r['lc_'+k+'_fraction']-v) for k,v in reference.items()}
        if max(errors.values())>=.05:
            numerical_failures.append(f'Land-cover native intersection mismatch at {r["cell_id"]}: {max(errors.values())}')
        native_errors['landcover_fraction'].extend(errors.values())
        sample['source_checks']['land_cover']={'independent_fractions':reference,'absolute_differences':errors,'tolerance':.05}
        for tech in ('wind','solar'):
            path=ROOT/'outputs/screening'/grid['existing_siting_run']/(tech+'_status.tif')
            reference=native_stats(path,cells[i],{
                'excluded':lambda a:a==1, 'uncertain':lambda a:a==2, 'potential':lambda a:a==3})
            diffs={key:abs(r[tech+'_'+key+'_fraction']-val) for key,val in reference.items()}
            native_errors['screening_fraction'].extend(diffs.values())
            if max(diffs.values())>=.03:
                numerical_failures.append(f'{tech} screening fraction native intersection mismatch at {r["cell_id"]}: {max(diffs.values())}')
            sample['source_checks'][tech+'_screening']={'independent_fractions':reference,'absolute_differences':diffs,'tolerance':.03}
        samples.append(sample)
    if not numerical_failures:
        checks.append('Fixed and stress examples agree with independent native-pixel intersection references within declared reprojection tolerances')

    prepared=read(ROOT/'data/screening/prepared/wellington_dufferin/preparation.json')['layers']
    frames={}
    def frame(key):
        if key not in frames:
            f=gpd.read_file(ROOT/prepared[key]['path']).to_crs(grid['crs'])
            f.geometry=shapely.make_valid(f.geometry.array);frames[key]=f
        return frames[key]
    def union_area(f,cell):
        selected=f[f.intersects(cell)]
        pieces=[g.intersection(cell) for g in selected.geometry]
        return shapely.union_all(pieces).area/1e6, sum(g.area>0 for g in pieces), sum(g.area for g in pieces)/1e6
    muni=frame('municipal');listing=read(ROOT/'data/public_sources/wco-september-2025.json')
    listed=set()
    for e in listing['entries']:
        m=e.get('official_boundary_match')
        if m and m['tier']!='Upper Tier Municipality':listed.add(str(m['id']))
    mtree=shapely.STRtree(muni.geometry.array)
    listed_geom=shapely.union_all(muni.loc[muni.MUNID.astype(str).isin(listed)].geometry.array)
    for i,r in enumerate(rows):
        point=shapely.Point(r['easting_m'],r['northing_m'])
        candidates=[j for j in mtree.query(point) if muni.geometry.iloc[j].covers(point)]
        require(bool(candidates), 'Unmatched pilot municipality needs explicit investigation')
        j=min(candidates,key=lambda x:str(muni.iloc[x].MUNID));mid=str(muni.iloc[j].MUNID)
        require(r['municipal_id']==mid and r['municipality']==muni.iloc[j].MUNICIPAL_NAME,'Municipal centre join differs')
        expected='Direct-listed unwilling (wind)' if mid in listed else 'No direct listing; support unverified'
        require(r['wind_host_record']==expected,'Unlisted interpreted as support or wrong wind record')
        close(r['wind_unwilling_fraction'],listed_geom.intersection(cells[i]).area/1e6,'Municipal fraction',atol=2e-8)
    checks.append('Every municipal centre match and wind-list overlap is verified; unlisted remains support-unverified')

    vector_keys={'water':'water','wetlands':'wetlands','built_up':'built_up','protected':'protected','ansi':'ansi',
                 'natural_heritage':'natural_heritage','reserve':'reserve','crown':'crown','airports':'airport','specialty_crops':'specialty_crop'}
    for source,column in vector_keys.items():
        f=frame(source)
        for i in chosen:close(rows[i][column+'_fraction'],union_area(f,cells[i])[0],column+' native geometry union',atol=2e-8)
    roads=frame('roads');roads=roads[roads.ROAD_ELEMENT_TYPE=='ROAD ELEMENT']
    ag=frame('agricultural_land_base')
    for i in chosen:
        pieces=[g.intersection(cells[i]) for g in roads.loc[roads.intersects(cells[i])].geometry]
        close(rows[i]['road_length_km'],shapely.union_all(pieces).length/1000,'Physical road length',atol=2e-8)
        for name in ('prime','candidate','specialty'):
            selected=ag[ag.Identification.str.lower().str.contains(name)]
            close(rows[i]['historic_agri_'+name+'_fraction'],union_area(selected,cells[i])[0],'Historic agriculture union',atol=2e-8)
    soil=frame('soil_cli');stree=shapely.STRtree(soil.geometry.array)
    for i,r in enumerate(rows):
        ids=stree.query(cells[i],predicate='intersects')
        if len(ids):
            areas=[soil.geometry.iloc[j].intersection(cells[i]).area for j in ids]
            j=ids[int(np.argmax(areas))];sr=soil.iloc[j]
            code=str(sr.CLI1).strip().removesuffix('.0')
            if code not in {'1','2','3','4','5','6','7','O','W'}:code='UNKNOWN'
        else:code='UNKNOWN'
        require(r['soil_cli1_dominant_polygon']==code,'Dominant soil category differs')
    for i in chosen:close(rows[i]['soil_mapping_fraction'],union_area(soil,cells[i])[0],'Soil coverage union',atol=2e-8)
    checks.append('All soil primary categories and sampled water/environment/agriculture/road union measurements agree with source geometry')

    vectors=read(ROOT/'data/screening/manifests/vectors.json')['layers']
    for key in ('hydro_lines','hydro_sites'):
        f=gpd.read_file(ROOT/vectors[key]['geojson']).to_crs(grid['crs'])
        f.geometry=shapely.make_valid(f.geometry.array)
        for i in chosen:
            distances=f.geometry.distance(cells[i].centroid)
            close(rows[i]['nearest_'+key+'_km'],float(distances.min()/1000),'Full provincial nearest '+key,atol=2e-8)
    odb=read(ROOT/'data/screening/manifests/additional_buildings.json')
    building_checks=[];base=frame('buildings')
    for i in chosen:
        cell=cells[i];geoms=list(base.loc[base.intersects(cell)].geometry)
        bb=project(Transformer.from_crs(grid['crs'],3347,always_xy=True).transform,
                   shapely.segmentize(cell,100)).bounds
        for part in odb['parts']:
            for rec in part['gpkg_files']:
                f=gpd.read_file(ROOT/rec['path'],bbox=bb).to_crs(grid['crs'])
                geoms.extend(shapely.make_valid(f.geometry.array))
        pieces=[g.intersection(cell) for g in geoms if g.intersects(cell)]
        area=shapely.union_all(pieces).area/1e6;raw=sum(g.area for g in pieces)/1e6
        records=sum(g.area>0 for g in pieces)
        close(rows[i]['building_footprint_fraction'],area,'ODB+Ontario footprint union',atol=2e-8)
        require(rows[i]['building_source_records']==records,'Building source record count differs')
        require(area<=raw+1e-10,'Footprint union exceeds sum')
        building_checks.append({'cell_id':rows[i]['cell_id'],'union_fraction':area,'summed_source_fraction':raw,
                                'overlap_removed_fraction':raw-area,'source_records':records})
    require(any(r['overlap_removed_fraction']>1e-4 for r in building_checks),'No actual building overlap was exercised')
    checks.append('Sampled ODB plus Ontario footprint union removes real overlaps and preserves nonunique source-record counts')

    clustering=read(run/'clustering.json');cm=clustering['metadata']
    require(cm['table_sha256']==sha(run/'location_table.json') and cm['cells_sha256']==sha(run/'cells.geojson'),'Clustering input hashes changed')
    require(cm['all_input_rows_retained'] and not cm['eligibility_filter_applied'] and not cm['suitability_scoring_enabled'],'Clustering scope changes')
    require(cm['code_sha256']==sha(ROOT/'tools/clustering/cluster_locations.py'),'Clustering code fingerprint changed')
    selected={key for values in table['feature_groups'].values() for key in values}
    require(all(definitions[k]['role']!='screening_context' for k in selected),'Siting outcome used as a cluster feature')
    require(not {'row','col','longitude','latitude','easting_m','northing_m','municipal_id','cell_id'} & selected,'Identifiers entered attribute distances')
    matrix=independent_matrix(table,clustering['preprocessing'])
    geo=read(run/'clusters.geojson')['features']; geo_lookup={(g['properties']['model_id'],g['properties']['cluster_id']):g for g in geo}
    model_checks={}; original_geoms=np.asarray([shape(f['geometry']) for f in exported],object)
    for model_id,model in clustering['models'].items():
        labels=np.asarray(model['labels']);k=model['k']
        require(len(labels)==n and set(labels)==set(range(1,k+1)),'Incomplete cluster assignments')
        components=component_counts(labels,rows)
        if model['method']=='ward':require(all(v==1 for v in components.values()),'Ward cluster is disconnected')
        metrics=model['metrics']
        require(components=={int(k):v for k,v in metrics['cluster_components'].items()},'Component metric disagrees')
        require(sum(components.values())==metrics['spatial_components_total'],'Total components disagree')
        areas=[];within=0
        for label in range(1,k+1):
            idx=np.where(labels==label)[0];areas.append(float(len(idx)))
            expected=shapely.union_all(original_geoms[idx]);f=geo_lookup[(model_id,label)];actual=shape(f['geometry'])
            require(actual.is_valid,'Invalid cluster geometry')
            require(actual.equals(expected),'Cluster is not the exact member-cell union')
            require(f['properties']['cell_count']==len(idx),'Cluster polygon count wrong')
            close(f['properties']['area_km2'],len(idx),'Cluster area wrong')
            require(f['properties']['n_components']==components[label],'Polygon component metadata wrong')
            summary=next(s for s in clustering['cluster_summaries'][model_id] if s['cluster_id']==label)
            require(summary['cell_count']==len(idx),'Cluster summary count wrong')
            for key,observed in summary['means'].items():
                vals=[rows[j][key] for j in idx if rows[j][key] is not None]
                close(observed,float(np.mean(vals)),'Cluster summary mean '+key)
            part=matrix[idx];distances=np.square(part-part.mean(axis=0)).sum(axis=1);within+=float(distances.sum())
            rep=next(e for e in clustering['representative_examples'][model_id] if e['cluster_id']==label)
            require(rep['row_index']==idx[int(np.argmin(distances))],'Representative is not nearest observed centroid member')
            require(rep['attributes']==rows[rep['row_index']],'Representative attributes changed')
        close(within,metrics['within_cluster_sum_squares'],'Independent within-cluster sum of squares',atol=1e-7)
        close([min(areas),float(np.median(areas)),max(areas)],
              [metrics['area_km2_min'],metrics['area_km2_median'],metrics['area_km2_max']],'Area statistics')
        model_checks[model_id]={'clusters':k,'rows':n,'exact_member_unions':True,'components':components,
                                'total_components':sum(components.values()),'all_ward_contiguous':model['method']!='ward' or all(v==1 for v in components.values())}
    require(len(geo)==sum(m['k'] for m in clustering['models'].values()),'Unexpected extra cluster polygons')
    sensitivity=clustering['sensitivity']
    require(len(sensitivity['labels'])==n,'Sensitivity experiment dropped rows')
    require(all(v==1 for v in component_counts(sensitivity['labels'],rows).values()),'Sensitivity Ward clusters disconnected')
    close(sensitivity['adjusted_rand_vs_primary'],
          adjusted_rand(sensitivity['labels'],clustering['models'][sensitivity['baseline_model']]['labels']),
          'Independent resource-family sensitivity adjusted Rand')
    for experiment in clustering['kmeans_seed_stability']['comparisons']:
        require(len(experiment['labels'])==n,'Seed comparison dropped rows')
        close(experiment['adjusted_rand_vs_seed17'],
              adjusted_rand(experiment['labels'],clustering['models'][clustering['primary']['kmeans']]['labels']),
              'Independent seed-stability adjusted Rand')
    labelled=list(csv.DictReader((run/'location_clusters.csv').open(newline='',encoding='utf-8-sig')))
    require(len(labelled)==n,'Cluster CSV loses rows')
    for i,r in enumerate(labelled):
        require(r['cell_id']==rows[i]['cell_id'],'Cluster CSV order differs')
        for method in ('ward','kmeans'):
            require(int(r[method+'_cluster'])==clustering['models'][clustering['primary'][method]]['labels'][i],'Primary CSV cluster differs')
    checks.append('All six models retain all rows; every cluster polygon is an exact cell union; all Ward zones are four-neighbour connected')
    checks.append('Independent feature-family transforms, all cluster means/areas, representatives and within-cluster sums agree')
    artifacts=['grid.json','location_table.json','Location Table.csv','Column Dictionary.csv','cells.geojson',
               'source_manifest.json','clustering.json','clusters.geojson','location_clusters.csv']
    return {'status':'failed' if numerical_failures else 'passed','numerical_failures':numerical_failures,
            'verified_utc':datetime.now(timezone.utc).isoformat(),
            'runtime_seconds':round(time.monotonic()-started,2),'rows':n,'columns':len(definitions),
            'input_files_verified':len(fingerprints),'map_protected_files_verified':len(baseline['files']),
            'checks_passed':checks,'source_fingerprints':fingerprints,
            'artifact_fingerprints':{name:sha(run/name) for name in artifacts},
            'verifier_sha256':sha(Path(__file__)),'fixed_and_stress_samples':samples,
            'native_raster_max_absolute_differences':{k:max(v) for k,v in native_errors.items()},
            'building_overlap_examples':building_checks,'models':model_checks,
            'scope':'Independent local data, geometry, assignment and arithmetic consistency; not legal clearance, field validation or proof of an optimal clustering method.',
            'limitations':['Native vector and average-raster geometry checks use fixed and stress samples; solar, municipality, soil primary category and structural/cluster checks cover all rows.',
                           'Raster aggregation is approximate: reference tolerances are 0.15 m/s wind, 0.25 degree mean slope, 0.05 land-cover fraction and 0.03 screening fraction. Independent references intersect densified cell footprints with native pixel rectangles.',
                           'Resource source resolution and dates remain unchanged. No site-level vacancy, agricultural designation, connection availability or legal conclusion is validated.',
                           'No live browser rendering or native Windows execution is verified by this audit.']}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--run',type=Path,default=DEFAULT)
    run=parser.parse_args().run.resolve()
    try:result=verify(run)
    except Exception as error:
        result={'status':'failed','verified_utc':datetime.now(timezone.utc).isoformat(),
                'error':str(error),'verifier_sha256':sha(Path(__file__))}
        (run/'independent_verification.json').write_text(json.dumps(result,indent=2)+'\n')
        raise
    (run/'independent_verification.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps({k:result[k] for k in ('status','rows','columns','input_files_verified','runtime_seconds','native_raster_max_absolute_differences')},indent=2))
    if result['status'] != 'passed':raise SystemExit(1)


if __name__=='__main__':main()
