"""Freeze additive public building footprints and physical road lines for Huntsville.

Uses retained publisher data only. No buffer, parcel or road width is invented.
Older Huntsville inputs, maps and results are not changed.
"""
from __future__ import annotations

import copy
from pathlib import Path
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds
import shapely
from shapely.geometry import box

sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import ROOT, DATA, owned, read_json, relative, sha256, utc_now, write_json, check_map_unchanged
from regional_vector_masks import source_record

RAW=DATA/'raw/2026-11-27/huntsville_footprint_comparison'
PREP=DATA/'prepared/huntsville_footprint_comparison'
VECTOR_MANIFEST=DATA/'manifests/huntsville_footprint_vectors.json'
RECEIPT=RAW/'Footprint Inputs Receipt.json'
CRS='EPSG:26917'


def artifact(path):
    return {'path':relative(path),'sha256':sha256(path),'bytes':path.stat().st_size}


def build():
    if RECEIPT.exists():
        saved=read_json(RECEIPT)
        for section in ('input_files','output_files'):
            for path,digest in saved[section].items():
                if sha256(owned(path))!=digest:raise ValueError('Frozen footprint input changed: '+path)
        print('Verified and reused frozen footprint comparison inputs',flush=True)
        return saved
    RAW.mkdir(parents=True,exist_ok=True);PREP.mkdir(parents=True,exist_ok=True)
    old=read_json(DATA/'config/huntsville_100km2.json')
    bounds=old['bounds'];domain=box(*bounds);halo=box(bounds[0]-1000,bounds[1]-1000,bounds[2]+1000,bounds[3]+1000)
    inputs={};repairs={}
    def admit(path,expected=None):
        path=owned(path);digest=sha256(path)
        if expected and digest!=expected:raise ValueError('Input hash changed: '+relative(path))
        inputs[relative(path)]=digest
        return path
    def repair(frame,key):
        invalid=~frame.geometry.is_valid
        repairs[key]=int(invalid.sum())
        if invalid.any():frame.loc[invalid,'geometry']=shapely.make_valid(frame.loc[invalid].geometry.array)
        if frame.geometry.isna().any() or frame.geometry.is_empty.any():raise ValueError('Unusable selected source geometry: '+key)
        return frame.reset_index(drop=True)
    def selected(path,layer=None,where=None):
        info=pyogrio.read_info(path,layer=layer)
        query=transform_bounds(CRS,info['crs'],*halo.bounds,densify_pts=101)
        frame=pyogrio.read_dataframe(path,layer=layer,bbox=query,where=where).to_crs(CRS)
        return frame[frame.intersects(halo)].copy()
    baseline=check_map_unchanged()
    vector_path=admit(DATA/'manifests/huntsville_vectors.json')
    prep_path=admit(DATA/'prepared/huntsville/preparation.json')
    vector_manifest=read_json(vector_path);preparation=read_json(prep_path)
    odb_path=admit(DATA/'manifests/additional_buildings.json');odb=read_json(odb_path)
    if odb['status']!='complete' or len(odb['parts'])!=3:raise ValueError('Complete retained Ontario building inventories required')
    lio=vector_manifest['layers']['buildings'];lio_file=admit(lio['geojson'],lio['sha256'])
    frame=repair(selected(lio_file),'lio_buildings')
    frame['evidence_source']='LIO Building to Scale'
    frame['source_feature_id']=frame['OGF_ID'].astype(str)
    frame['source_provider']='Geospatial Ontario'
    frame['source_dataset']='Building to Scale'
    frame['source_type']=frame['BUILDING_TYPE'].astype(str)
    frames=[frame];components=[{'id':'lio_buildings','source_url':lio['source_url'],
        'license':lio['license'],'input':artifact(lio_file),'halo_features':len(frame),
        'study_features':int(frame.intersects(domain).sum()),'limitations':lio['limitations']}]
    for part in odb['parts']:
        if part['status']!='complete':raise ValueError('Incomplete ODB source part')
        # Check source archives as well as complete native GeoPackages. Extraction
        # is a bounded spatial query but all files remain independently available.
        archive=admit(part['download']['path'],part['download']['sha256'])
        for record in part['gpkg_files']:
            path=admit(record['path'],record['sha256'])
            for layer in record['layers']:
                frame=repair(selected(path,layer['name']),part['id'])
                frame['evidence_source']='StatsCan ODB v3 '+part['id']
                frame['source_feature_id']=frame['id'].astype(str)
                frame['source_provider']=frame['source'].astype(str)
                frame['source_dataset']=frame['dataset'].astype(str)
                frame['source_type']=frame['type'].astype(str)
                frames.append(frame)
                components.append({'id':part['id'],'source_url':odb['source_url'],
                    'download_url':part['download']['url'],'publisher':odb['publisher'],
                    'license':odb['licence'],'license_url':odb['licence_url'],
                    'release_date':odb['release_date'],'collection_period':odb['source_collection_period'],
                    'input':artifact(path),'archive':artifact(archive),'layer':layer['name'],
                    'halo_features':len(frame),'study_features':int(frame.intersects(domain).sum()),
                    'local_providers':frame['source_provider'].value_counts().to_dict(),
                    'local_source_types':frame['source_type'].value_counts().to_dict(),
                    'limitations':odb['limitations']})
    buildings=gpd.GeoDataFrame(pd.concat(frames,ignore_index=True),geometry='geometry',crs=CRS)
    if not buildings.geom_type.isin(['Polygon','MultiPolygon']).all():raise ValueError('Non-polygon in building footprints')
    buildings['evidence_id']=[f'HB-{i:06d}' for i in range(len(buildings))]
    # Keep the interpretation/identity fields needed for footprint audit. Original
    # full attributes remain in immutable public sources, not duplicated addresses.
    buildings=buildings[['evidence_id','evidence_source','source_feature_id','source_provider','source_dataset','source_type','geometry']]
    raw_buildings=RAW/'buildings.geojson';buildings.to_crs(4326).to_file(raw_buildings,driver='GeoJSON',engine='pyogrio')
    # Reproject the saved raw form so independent raw-source rasterization and
    # prepared geometry have exactly the same coordinate lineage.
    buildings=pyogrio.read_dataframe(raw_buildings).to_crs(CRS)
    building_gpkg=PREP/'buildings.gpkg';pyogrio.write_dataframe(buildings,building_gpkg,layer='buildings',driver='GPKG')
    building_record={'status':'ok','title':'Huntsville public building footprints: Ontario plus Statistics Canada ODB v3',
        'geojson':relative(raw_buildings),'sha256':sha256(raw_buildings),'bytes':raw_buildings.stat().st_size,
        'source_url':odb['source_url'],'publisher':'Statistics Canada; Geospatial Ontario; contributing local governments',
        'license':'Open Government Licence – Canada / Ontario','license_url':odb['licence_url'],
        'feature_count':len(buildings),'source_components':components,'crs':'EPSG:4326',
        'scope':'Complete spatial selections from retained native public inventories; study plus1km halo; whole intersecting footprints retained.',
        'query_bbox':list(transform_bounds(CRS,4326,*halo.bounds,densify_pts=101)),
        'geometry_processing':'Valid original footprints; repairs logged; no simplification, buffer, hull, parcel substitution or use inference.',
        'limitations':['Not all real-world or current buildings are guaranteed mapped.',
            'Local ODB type values are unclassified; these are mapped building footprints, not verified residential-house labels.',
            'Source overlaps are preserved with provenance; feature counts are not unique real-world building counts and must not be summed as occupied area.',
            'No surrounding-house buffer is added. Raster cells touched by footprints may extend beyond actual walls at20m resolution.',
            '2025 publication/collection dates do not prove current feature observation dates.']}

    additions_path=admit(DATA/'manifests/additional_sources.json')
    road_record=read_json(additions_path)['layers']['roads'];native=source_record('roads',road_record)
    native_manifest=admit(road_record['native_files_manifest'],road_record['native_files_manifest_sha256'])
    for member in read_json(native_manifest)['files']:inputs[member['path']]=member['sha256']
    admit(road_record['archive'],road_record['archive_sha256'])
    roads=repair(selected(native['path'],native['layer'],"ROAD_ELEMENT_TYPE = 'ROAD ELEMENT'"),'roads')
    if not roads.ROAD_ELEMENT_TYPE.eq('ROAD ELEMENT').all():raise ValueError('Nonphysical road selected')
    raw_roads=RAW/'roads.geojson';roads.to_crs(4326).to_file(raw_roads,driver='GeoJSON',engine='pyogrio')
    roads=pyogrio.read_dataframe(raw_roads).to_crs(CRS)
    roads_gpkg=PREP/'roads.gpkg';pyogrio.write_dataframe(roads,roads_gpkg,layer='roads',driver='GPKG')
    physical_record={'status':'ok','title':'All physical Ontario Road Network road elements in Huntsville',
        'geojson':relative(raw_roads),'sha256':sha256(raw_roads),'bytes':raw_roads.stat().st_size,
        'feature_count':len(roads),'source_url':road_record['source_url'],'publisher':road_record['publisher'],
        'license':road_record['license'],'crs':'EPSG:4326','source_layer':native['layer'],
        'source_data_path':relative(native['path']),'native_provenance':native['evidence'],
        'selection':"ROAD_ELEMENT_TYPE = 'ROAD ELEMENT'",'query_bbox':building_record['query_bbox'],
        'scope':'All physical road classes; study plus1kmhalo; full source geometries retained; ferry and virtual connections excluded.',
        'geometry_processing':'No width, buffer, class threshold or property boundary assigned; original sourceXY centreline retained.',
        'limitations':road_record['limitations']+['The requested any-road exclusion is implemented as an explicitly labelled20mroad-crossing-cell study proxy. It is not a measured road occupation width; adjacent land in the same cell is conservatively removed.']}
    for key,record,frame,path in [('buildings',building_record,buildings,building_gpkg),('roads',physical_record,roads,roads_gpkg)]:
        vector_manifest['layers'][key]=record
        preparation['layers'][key]={'status':'ok','path':relative(path),'sha256':sha256(path),'source_sha256':record['sha256'],
            'raw_feature_count':len(frame),'feature_count':len(frame),'crs':CRS,'columns':list(frame.columns),
            'source_url':record['source_url'],'license':record['license'],'scope':record['scope'],
            'limitations':record['limitations'],'geometry_processing':record['geometry_processing']}
    vector_manifest.update(created_utc=utc_now(),public_sources_only=True,pilot='Huntsville footprint comparison',
                           parent_manifest=relative(vector_path),parent_manifest_sha256=sha256(vector_path))
    preparation.update(prepared_utc=utc_now(),parent_preparation=relative(prep_path),
                       parent_preparation_sha256=sha256(prep_path),comparison_scope='Additive building footprint and physical-road source overrides only; old files unchanged.')
    write_json(VECTOR_MANIFEST,vector_manifest);write_json(PREP/'preparation.json',preparation)
    transform=from_origin(bounds[0],bounds[3],20,20);shape=(500,500)
    building_mask=rasterize(((g,1) for g in buildings.geometry.array),out_shape=shape,transform=transform,all_touched=True,dtype='uint8')
    road_mask=rasterize(((g,1) for g in roads.geometry.array),out_shape=shape,transform=transform,all_touched=True,dtype='uint8')
    exact_buildings=shapely.intersection(buildings.geometry.array,domain)
    union=shapely.union_all(exact_buildings)
    stats={'building_source_features_halo':len(buildings),'building_source_features_study':int(buildings.intersects(domain).sum()),
           'building_union_area_km2':float(union.area/1e6),'building_touched20m_area_km2':float(building_mask.sum()*.0004),
           'physical_road_features_halo':len(roads),'physical_road_features_study':int(roads.intersects(domain).sum()),
           'physical_road_length_km':float(shapely.length(shapely.union_all(shapely.intersection(roads.geometry.array,domain)))/1000),
           'road_touched20m_area_km2':float(road_mask.sum()*.0004),
           'building_and_road_overlap20m_km2':float(np.count_nonzero(building_mask & road_mask)*.0004)}
    outputs=[raw_buildings,raw_roads,building_gpkg,roads_gpkg,VECTOR_MANIFEST,PREP/'preparation.json']
    receipt={'schema_version':1,'created_utc':utc_now(),'public_sources_only':True,'study_bounds':bounds,'crs':CRS,
        'source_components':components,'geometry_repairs':repairs,'statistics':stats,'road_widths_available':False,
        'road_representation':'Physical centreline geometry; conservative20m crossed-cell proxy, not a measured occupied corridor.',
        'building_representation':'Source polygon footprints only; no extra surrounding setback. All-touch20m edge overhang remains explicit.',
        'input_files':inputs,'output_files':{relative(p):sha256(p) for p in outputs},
        'parent_manifests_unchanged':sha256(vector_path)==inputs[relative(vector_path)] and sha256(prep_path)==inputs[relative(prep_path)],
        'map_before':baseline,'map_after':check_map_unchanged(),'code':artifact(Path(__file__))}
    write_json(RECEIPT,receipt)
    print(stats,flush=True)
    return receipt


if __name__=='__main__':build()
