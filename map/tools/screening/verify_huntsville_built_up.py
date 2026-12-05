"""Independently audit Huntsville's public built-up geometry composite.

Reads original native records and retained public query responses, rather than
reusing the acquisition builder's transformation functions.
"""
from __future__ import annotations
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import geopandas as gpd
import numpy as np
import pyogrio
import shapely
from shapely.geometry import box
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds

sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import ROOT, owned, read_json, write_json, sha256, relative, utc_now, check_map_unchanged


def require(condition,message):
    if not condition:raise ValueError(message)


def main():
    manifest_path=ROOT/'data/screening/manifests/huntsville_vectors.json'
    config_path=ROOT/'data/screening/config/huntsville_100km2.json'
    config=read_json(config_path);manifest=read_json(manifest_path);record=manifest['layers']['built_up']
    output=ROOT/'data/screening/raw/2026-11-27/huntsville/Built-up Verification.json'
    require(record.get('population_centre_count')==1,'Final population-centre composite is not ready')
    before=check_map_unchanged();checked={}
    def admit(path,expected=None):
        path=owned(path);digest=sha256(path)
        require(expected is None or digest==expected,'Source hash mismatch: '+relative(path))
        checked[relative(path)]=digest
        return path
    admit(manifest_path);admit(config_path)
    composite=admit(record['geojson'],record['sha256'])
    actual=gpd.read_file(composite).to_crs(config['crs'])
    bbox=tuple(record['query_bbox']);region=box(*config['bounds'])
    components=record['source_components']
    require(len(components)==3,'Unexpected built-up source components')
    expected=[];component_results=[]

    # Original complete LIO source, with its retained query-page fingerprints.
    lio=components[0]
    require(lio['publisher']=='Geospatial Ontario','Unexpected LIO publisher')
    source=admit(lio['geojson'],lio['sha256'])
    for page in lio.get('pages',[]):admit(page['path'],page['sha256'])
    frame=gpd.read_file(source,bbox=bbox).to_crs(4326)
    frame=frame[frame.intersects(box(*bbox))]
    expected.extend(frame.to_crs(config['crs']).geometry.tolist())
    component_results.append({'component':'LIO','selected_features':len(frame),'public_source':lio['source_url']})

    # Verify the official CanVec archive against every extracted file, then
    # select original residential-area polygons directly from the geodatabase.
    canvec=components[1]
    archive=admit(canvec['archive'],canvec['archive_sha256'])
    native_manifest=admit(canvec['native_files_manifest'],canvec['native_files_manifest_sha256'])
    members=read_json(native_manifest)['files']
    for member in members:admit(member['path'],member['sha256'])
    native_root=owned(canvec['native_data_path']).parent
    with ZipFile(archive) as zipped:
        for item in zipped.infolist():
            if item.is_dir():continue
            path=native_root/item.filename
            require(path.is_file(),'Missing native archive member '+item.filename)
            require(path.read_bytes()==zipped.read(item),'Archive member differs from retained native data: '+item.filename)
    info=pyogrio.read_info(owned(canvec['native_data_path']),layer=canvec['layer'])
    native_bbox=transform_bounds('EPSG:4326',info['crs'],*bbox,densify_pts=41)
    frame=pyogrio.read_dataframe(owned(canvec['native_data_path']),layer=canvec['layer'],bbox=native_bbox).to_crs(4326)
    frame=frame[frame.intersects(box(*bbox))]
    require(len(frame)==canvec['feature_count'],'CanVec selection count differs')
    expected.extend(frame.to_crs(config['crs']).geometry.tolist())
    component_results.append({'component':'CanVec residential polygons','selected_features':len(frame),
        'source_dates':sorted(frame.md_temporal_extent_date_min.astype(str).unique().tolist()),'public_source':canvec['source_url']})

    # Statistics Canada's retained query pages are the original response
    # geometries. Their union must equal the downloaded selected layer exactly.
    population=components[2]
    require(population['publisher']=='Statistics Canada','Unexpected population-centre publisher')
    source=admit(population['geojson'],population['sha256'])
    frames=[]
    for page in population.get('pages',[]):
        path=admit(page['path'],page['sha256']);frames.append(gpd.read_file(path).to_crs(config['crs']))
    require(bool(frames),'Population-centre original query responses missing')
    raw=shapely.union_all([g for f in frames for g in f.geometry])
    frame=gpd.read_file(source).to_crs(config['crs'])
    require(len(frame)==1 and frame.PCNAME.eq('Huntsville').all(),'Wrong population centre selected')
    require(frame.PCUID.astype(str).str.zfill(4).eq('0383').all(),'Wrong population centre ID')
    require(frame.PRUID.astype(str).eq('35').all(),'Population centre is outside Ontario')
    require(raw.symmetric_difference(shapely.union_all(frame.geometry)).area<.01,'Population query and downloaded geometries differ')
    expected.extend(frame.geometry.tolist())
    component_results.append({'component':'Statistics Canada 2021 population centre','selected_features':len(frame),
        'identifier':'0383','name':'Huntsville','polygon_area_km2':float(raw.area/1e6),'public_source':population['source_url'],
        'interpretation':'Density-defined settlement proxy; digital geometry includes water and is not exact occupied ground.'})

    require(all(g.is_valid for g in expected),'An original source geometry needs an explicit repair audit')
    require(actual.geometry.is_valid.all(),'Composite has invalid geometry')
    source_union=shapely.union_all(expected);actual_union=shapely.union_all(actual.geometry)
    difference=float(actual_union.symmetric_difference(source_union).area)
    require(difference<.01,'Composite differs from original source polygon union')
    require(len(actual)==sum(r['selected_features'] for r in component_results),'Composite count mismatch')
    xmin,ymin,xmax,ymax=config['bounds'];step=config['sample_m']
    shape=(round((ymax-ymin)/step),round((xmax-xmin)/step));transform=from_origin(xmin,ymax,step,step)
    expected_mask=rasterize(((g,1)for g in expected),out_shape=shape,transform=transform,all_touched=True,dtype='uint8')
    actual_mask=rasterize(((g,1)for g in actual.geometry),out_shape=shape,transform=transform,all_touched=True,dtype='uint8')
    require(np.array_equal(expected_mask,actual_mask),'Composite changes the independent 20m source occupancy mask')
    prepared_manifest=admit(config['preparation_manifest'])
    prepared_record=read_json(prepared_manifest)['layers']['built_up']
    require(prepared_record['source_sha256']==record['sha256'],'Prepared built-up input points to a superseded composite')
    prepared_path=admit(prepared_record['path'],prepared_record['sha256'])
    prepared=gpd.read_file(prepared_path).to_crs(config['crs'])
    prepared_mask=rasterize(((g,1)for g in prepared.geometry),out_shape=shape,transform=transform,all_touched=True,dtype='uint8')
    require(np.array_equal(expected_mask,prepared_mask),'Prepared built-up geometry changes source occupancy')
    result={'passed':True,'created_utc':utc_now(),'manifest_sha256':sha256(manifest_path),
        'config_sha256':sha256(config_path),'inputs_checked':checked,'components':component_results,
        'source_union_symmetric_difference_m2':difference,'source_polygon_union_inside_study_km2':float(source_union.intersection(region).area/1e6),
        'all_touched_mask_pixels':int(actual_mask.sum()),'all_touched_mask_area_km2':float(actual_mask.sum()*step**2/1e6),
        'no_buffer_hull_or_simplification_detected':True,'independent_mask_equal':True,'prepared_geometry_mask_equal':True,
        'interpretation':['The 2021 population-centre polygon is an explicitly adopted dense-settlement proxy, not a current building footprint or legal approval boundary.',
            'CanVec source observations are 1994. Data-download/package dates do not establish present conditions.',
            'Digital population-centre geometry includes water, which remains independently excluded; overlaps must not be summed as separate area.'],
        'code':{'path':relative(Path(__file__)),'sha256':sha256(Path(__file__))},
        'main_map_before':before,'main_map_after':check_map_unchanged()}
    write_json(output,result)
    print(json.dumps({k:result[k] for k in ['passed','components','source_union_symmetric_difference_m2','source_polygon_union_inside_study_km2','all_touched_mask_area_km2']},indent=2))


if __name__=='__main__':main()
