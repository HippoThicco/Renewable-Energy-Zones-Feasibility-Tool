"""Cache public evidence for the independent 10 × 10 km Huntsville study.

No existing region manifest or map is updated. Native national/provincial inputs
are shared within this independent project; regional queries and terrain are new.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
from pyproj import Transformer
import rasterio
from rasterio.warp import transform_bounds
import shapely
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, DATA, read_json, write_json, sha256, relative, owned, utc_now, check_map_unchanged
import download_vectors as vectors
import download_rasters as rasters
from regional_vector_masks import source_record, agriculture_source

RAW = DATA/'raw/2026-11-27/huntsville'
PREP = DATA/'prepared/huntsville'
CONFIG = DATA/'config/huntsville_100km2.json'
VECTOR_MANIFEST = DATA/'manifests/huntsville_vectors.json'
RASTER_MANIFEST = DATA/'manifests/huntsville_rasters.json'
BUNDLE = RAW/'Prepared Inputs Receipt.json'
CRS = 'EPSG:26917'


def configuration():
    if CONFIG.exists():
        return read_json(CONFIG)
    payload = vectors.request_json('https://geolocator.api.geo.ca/',
        {'q':'37 Main Street East, Huntsville, Ontario','lang':'en','keys':'locate'},
        RAW/'centre/geolocator.json')
    matches = [r for r in payload if r.get('key')=='locate' and r.get('name')=='37 Main Street East, Town Of Huntsville, Ontario']
    if len(matches)!=1:
        raise ValueError('Public geolocation address selection is not unique')
    point=matches[0];lon,lat=float(point['lng']),float(point['lat'])
    if not (-79.23<lon<-79.20 and 45.31<lat<45.34):
        raise ValueError('Unexpected Huntsville address coordinates')
    x,y=Transformer.from_crs(4326,CRS,always_xy=True).transform(lon,lat)
    bounds=[x-5000,y-5000,x+5000,y+5000]
    config={'schema_version':1,'study_id':'huntsville-100km2','name':'Huntsville · 100 km²',
        'node_prefix':'HV','crs':CRS,'bounds':bounds,'cell_size_m':1000,'sample_m':20,
        'centre':{'longitude':lon,'latitude':lat,'easting_m':x,'northing_m':y,
            'source_url':'https://geolocator.api.geo.ca/?q=37%20Main%20Street%20East%2C%20Huntsville%2C%20Ontario&lang=en&keys=locate',
            'official_address_reference':'https://www.huntsville.ca/contact-us/',
            'label':'Downtown reference: Huntsville Town Hall address, 37 Main Street East',
            'interpretation':'NRCan interpolated address point used as an approximate downtown anchor; not a municipal centroid, surveyed building centroid or legal boundary.',
            'response':relative(RAW/'centre/geolocator.json'),'response_sha256':sha256(RAW/'centre/geolocator.json')},
        'vector_manifest':relative(VECTOR_MANIFEST),'preparation_manifest':relative(PREP/'preparation.json'),
        'raster_manifest':relative(RASTER_MANIFEST),
        'infrastructure':'data/screening/raw/2026-11-27/huntsville_infrastructure',
        'area_km2':100.0,'grid_note':'10 km by 10 km square in NAD83 / UTM zone17N, centred exactly on the recorded address coordinate; 100 one-km parents and 250,000 twenty-metre cells.'}
    write_json(CONFIG,config)
    return config


def verified_path(record):
    path=owned(record['geojson'])
    if sha256(path)!=record['sha256']:raise ValueError('Raw source changed: '+str(path))
    return path


def empty_frame(columns, crs=4326):
    return gpd.GeoDataFrame({c:pd.Series(dtype='object') for c in columns if c!='geometry'},geometry=gpd.GeoSeries([],crs=crs),crs=crs)


def raw_frame(key,record,bbox):
    path=verified_path(record)
    if record.get('feature_count',1)==0:
        fields=record.get('columns')
        if not fields and record.get('metadata'):
            fields=[f['name'] for f in read_json(owned(record['metadata'])).get('fields',[])]
        return empty_frame(fields or [])
    info=pyogrio.read_info(path)
    if not info['crs']:raise ValueError('Missing raw CRS '+key)
    query=transform_bounds(4326,info['crs'],*bbox,densify_pts=21)
    return pyogrio.read_dataframe(path,bbox=query)


def selected_native(key,record,bbox):
    source=source_record(key,record)
    query=transform_bounds(4326,source['crs'],*bbox,densify_pts=21)
    f=pyogrio.read_dataframe(source['path'],layer=source['layer'],bbox=query).to_crs(4326)
    folder=RAW/'vectors'/key;folder.mkdir(parents=True,exist_ok=True)
    path=folder/(key+'.geojson')
    f.to_file(path,driver='GeoJSON',engine='pyogrio')
    result={**copy.deepcopy(record),'status':'ok','geojson':relative(path),'sha256':sha256(path),
        'bytes':path.stat().st_size,'feature_count':len(f),'crs':'EPSG:4326','query_bbox':list(bbox),
        'scope':'Huntsville study plus1km halo; full intersecting source features retained',
        'columns':list(f.columns),'native_provenance':source['evidence'],
        'transformation':'Native geodatabase spatial selection; reprojection toEPSG4326, no geometry simplification or clipping'}
    return result,f


def agriculture(bbox):
    src=agriculture_source()
    query=transform_bounds(4326,src['crs'],*bbox,densify_pts=21)
    frame=pyogrio.read_dataframe(src['path'],layer=src['layer'],bbox=query).to_crs(4326)
    p=RAW/'vectors/agricultural_land_base/agricultural_land_base.gpkg';p.parent.mkdir(parents=True,exist_ok=True)
    # GeoJSON has no schema when it contains zero features. Keep an actual typed
    # layer so independent readers retain Identification on this empty selection.
    pyogrio.write_dataframe(frame,p,layer='agricultural_land_base',driver='GPKG',geometry_type='Unknown')
    record={**read_json(DATA/'manifests/vectors.json')['layers']['agricultural_land_base'],
        'geojson':relative(p),'sha256':sha256(p),'bytes':p.stat().st_size,'feature_count':len(frame),
        'crs':'EPSG:4326','format':'GPKG','query_bbox':list(bbox),'columns':list(frame.columns),
        'scope':'Selection from complete retained2018GreaterGoldenHorseshoe agricultural land-base archive; Huntsville is outside its regional coverage.',
        'native_provenance':src['evidence'],'designation_coverage':'outside_regional_inventory',
        'scope_status':'outside_source_scope','scope_note':'Huntsville lies outside this historical Greater Golden Horseshoe regional designation inventory. Missing local agricultural designations require later review; absence is not clearance.',
        'limitations':['This GGH2018inventory does not establish current agricultural designations in Huntsville. Zero mapped features is not proof of no prime or specialty-crop land; retain later policy review.']}
    return record,frame


def supplement_built_up(record, frame, bbox):
    """Add mapped settlement polygons where the LIO inventory has a local gap."""
    folder=RAW/'canvec_manmade';folder.mkdir(parents=True,exist_ok=True)
    archive=folder/'canvec_50K_ON_ManMade_fgdb.zip'
    download_url='https://ftp.maps.canada.ca/pub/nrcan_rncan/vector/canvec/fgdb/ManMade/canvec_50K_ON_ManMade_fgdb.zip'
    download=rasters.download(download_url,archive)
    native=folder/'native';gdb=native/'canvec_50K_ON_ManMade.gdb'
    if not gdb.exists():
        with ZipFile(archive) as z:
            for item in z.infolist():
                if not (native/item.filename).resolve().is_relative_to(native.resolve()):
                    raise ValueError('Unsafe public archive member')
            z.extractall(native)
    members=[{'path':relative(p),'sha256':sha256(p),'bytes':p.stat().st_size}
             for p in sorted(native.rglob('*')) if p.is_file()]
    native_receipt=folder/'native_files.json'
    if native_receipt.exists():
        if read_json(native_receipt)['files']!=members:
            raise ValueError('CanVec native inputs changed')
    else:write_json(native_receipt,{'archive_sha256':download['sha256'],'files':members})
    layer='residential_area_2';info=pyogrio.read_info(gdb,layer=layer)
    selection=transform_bounds(4326,info['crs'],*bbox,densify_pts=21)
    extra=pyogrio.read_dataframe(gdb,layer=layer,bbox=selection).to_crs(4326)
    extra=extra[extra.intersects(box(*bbox))].copy()
    # GPKG field names are case-insensitive. Preserve both publishers' area/
    # length attributes without colliding with Statistics Canada's SHAPE_*.
    extra=extra.rename(columns={'Shape_Length':'canvec_shape_length','Shape_Area':'canvec_shape_area'})
    extra['source_inventory']='CanVec residential area'
    extra['source_feature_id']=extra['feature_id']
    base=frame.to_crs(4326).copy();base['source_inventory']='LIO built-up area'
    _,population_record=vectors.fetch_arcgis({'id':'population_centres_2021',
        'title':'Statistics Canada 2021 population centres',
        'source':'https://www150.statcan.gc.ca/n1/pub/92-160-g/92-160-g2021002-eng.htm',
        'endpoint':'https://geo.statcan.gc.ca/geo_wa/rest/services/2021/Digital_boundary_files/MapServer/7',
        'license':'Statistics Canada Open Licence','publisher':'Statistics Canada'})
    population=raw_frame('population_centres_2021',population_record,bbox).to_crs(4326)
    if not population.empty and (not population.PCNAME.eq('Huntsville').all() or not population.PRUID.astype(str).eq('35').all()):
        raise ValueError('Unexpected settlement selected for this Huntsville test')
    population['source_inventory']='Statistics Canada 2021 population centre (density-defined settlement proxy)'
    population['source_feature_id']=population.PCPUID.astype(str)
    population_record.update(license_url='https://www.statcan.gc.ca/en/reference/licence',
        screening_role='Density-defined settlement exclusion proxy; not an individual-building footprint, municipal boundary or planning envelope',
        reference_date='2021-01-01',
        limitations=['Census population-centre boundaries describe a statistically defined settlement, not precise building occupation or legal project permissions.',
            'Digital boundaries include water; mapped water exclusions also apply independently. Do not add overlapping exclusion areas.',
            'This is a 2021 settlement boundary and may not contain later urban expansion.'])
    combined=gpd.GeoDataFrame(pd.concat([base,extra,population],ignore_index=True),geometry='geometry',crs=4326)
    out=RAW/'vectors/built_up/built_up_composite.geojson';out.parent.mkdir(parents=True,exist_ok=True)
    combined.to_file(out,driver='GeoJSON',engine='pyogrio')
    source_url='https://open.canada.ca/data/en/dataset/fd4369a4-21fe-4070-914a-067474da0fd6'
    component={'source_url':source_url,'publisher':'Natural Resources Canada','license':'Open Government Licence – Canada',
        'license_url':'https://open.canada.ca/en/open-government-licence-canada',
        'archive':relative(archive),'archive_sha256':download['sha256'],'native_data_path':relative(gdb),'layer':layer,
        'native_files_manifest':relative(native_receipt),'native_files_manifest_sha256':sha256(native_receipt),
        'feature_count':len(extra),'observed_dates':sorted(extra['md_temporal_extent_date_min'].astype(str).unique().tolist()),
        'definition_reference':relative(native/'SRDB_EXPL_ESSIM_50K_Manmade.gfc.xml'),
        'definition':'Mapped residential areas include residential and light commercial or industrial use; this is a mapped settlement footprint, not a municipality or individual-building buffer.',
        'limitations':['The two local CanVec polygons have 1994 source observations. Current urban expansion may extend beyond the mapped footprints.','The 2019 package date and 2026 download date are not observation dates.','No buffer, convex hull or arbitrary density cutoff was applied.']}
    updated={**copy.deepcopy(record),'title':'Public built-up screen: LIO, CanVec and 2021 Huntsville population centre',
        'geojson':relative(out),'sha256':sha256(out),'bytes':out.stat().st_size,'feature_count':len(combined),
        'scope':'Huntsville study plus 1 km halo; mapped built-up polygons plus the explicitly labelled 2021 density-defined settlement proxy',
        'query_bbox':list(bbox),'source_url':source_url,'source_components':[record,component,population_record],
        'license':'Open Government Licence – Canada / Ontario; Statistics Canada Open Licence','publisher':'Natural Resources Canada / Geospatial Ontario / Statistics Canada',
        'local_lio_feature_count':len(base),'supplemental_feature_count':len(extra),
        'population_centre_count':len(population),
        'limitations':record.get('limitations',[])+component['limitations']+population_record['limitations'],
        'transformation':'Source-native polygons reprojected to EPSG:4326 and concatenated without buffering, clipping or simplification.'}
    write_json(folder/'built_up_source_receipt.json',updated)
    return updated,combined


def prepare_vectors(config):
    original=read_json(DATA/'manifests/vectors.json')['layers']
    province=read_json(DATA/'manifests/provincial_sources.json')['layers']
    additions=read_json(DATA/'manifests/additional_sources.json')['layers']
    crown=read_json(DATA/'manifests/additional_crown.json')['layers']['clupa_primary']
    x0,y0,x1,y1=config['bounds']
    halo=transform_bounds(CRS,4326,x0-1000,y0-1000,x1+1000,y1+1000,densify_pts=21)
    studybox=box(x0-1000,y0-1000,x1+1000,y1+1000)
    vectors.RAW=RAW/'vectors';vectors.PILOT_BBOX=list(transform_bounds(CRS,4326,x0,y0,x1,y1,densify_pts=21));vectors.HALO_BBOX=list(halo)
    new_keys=('soil_cli','natural_heritage','streams')
    def fetch(key):
        old=original[key]
        return vectors.fetch_arcgis({'id':key,'title':old['title'],'source':old['source_url'],
            'endpoint':old['endpoint'],'license':old['license'],'publisher':old['publisher']})
    with ThreadPoolExecutor(max_workers=3) as pool:
        fetched=dict(pool.map(fetch,new_keys))
    result={};prepared={}
    for key in original:
        if key in fetched:
            record=fetched[key];frame=raw_frame(key,record,halo)
        elif key in {'water','wetlands','protected','roads'}:
            record,frame=selected_native(key,additions[key],halo)
        elif key=='agricultural_land_base':
            record,frame=agriculture(halo)
        elif key=='crown':
            record=copy.deepcopy(crown);frame=raw_frame(key,record,halo)
        else:
            if key not in province:
                raise ValueError('No complete public inventory for '+key)
            record=copy.deepcopy(province[key]);frame=raw_frame(key,record,halo)
        if key=='built_up':
            record,frame=supplement_built_up(record,frame,halo)
        result[key]=record
        if frame.crs is None:raise ValueError('Prepared source lacks CRS '+key)
        projected=frame.to_crs(CRS)
        if len(projected):
            projected=projected[projected.intersects(studybox)].copy()
            bad=~projected.geometry.is_valid
            repaired=int(bad.sum())
            if repaired:projected.loc[bad,'geometry']=shapely.make_valid(projected.loc[bad].geometry.array)
            if projected.geometry.is_empty.any() or projected.geometry.isna().any():raise ValueError('Unusable '+key+' geometry')
        else:repaired=0
        # Stable identity used by table descriptions; preserves source ID separately.
        projected['source_record_index']=np.arange(len(projected))
        p=PREP/'vectors'/(key+'.gpkg');p.parent.mkdir(parents=True,exist_ok=True)
        pyogrio.write_dataframe(projected,p,layer=key,driver='GPKG',geometry_type='Unknown')
        prepared[key]={'status':'ok','path':relative(p),'sha256':sha256(p),
            'source_sha256':record['sha256'],'raw_feature_count':record['feature_count'],'feature_count':len(projected),
            'invalid_projected_geometries_repaired':repaired,'crs':CRS,'columns':list(projected.columns),
            'scope':'Huntsville10kmstudy plus1km attribute halo; complete selected source features retained',
            'query_bbox':list(halo),'source_url':record['source_url'],'license':record.get('license'),
            'limitations':record.get('limitations',[]),
            **{k:record[k] for k in ('scope_status','scope_note') if k in record}}
        print(key,len(projected),'prepared',flush=True)
    write_json(VECTOR_MANIFEST,{'schema_version':1,'pilot':'Huntsville100km²','pilot_bbox':vectors.PILOT_BBOX,
        'download_halo_bbox':list(halo),'public_sources_only':True,'layers':result,'created_utc':utc_now(),
        'coverage_note':'Whole-province sources or complete local source queries; old Wellington–Dufferin halo selections are not reused as Huntsville absence evidence.'})
    write_json(PREP/'preparation.json',{'prepared_utc':utc_now(),'study_config':relative(CONFIG),
        'study_config_sha256':sha256(CONFIG),'grid':{'crs':CRS,'bounds':config['bounds'],'cell_size_m':20,'width':500,'height':500},
        'layers':prepared,'errors':{},'map':check_map_unchanged(),
        'coverage_note':'Historical regional agricultural designation data does not cover Huntsville; missing-designation review remains nonblocking under reviewed policy rules.'})


def prepare_rasters(config):
    saved=read_json(DATA/'manifests/rasters.json')['layers']
    x0,y0,x1,y1=config['bounds']
    bbox=transform_bounds(CRS,4326,x0,y0,x1,y1,densify_pts=21)
    halo=transform_bounds(CRS,4326,x0-1000,y0-1000,x1+1000,y1+1000,densify_pts=21)
    result={}
    for key in ('wind','solar','crop_cover'):
        record=copy.deepcopy(saved[key]);p=owned(record['raster'])
        if sha256(p)!=record['sha256']:raise ValueError('Raster changed '+key)
        record['huntsville_coverage']=rasters.describe_raster(p,band=record.get('band',1),pilot=bbox)
        if record['huntsville_coverage']['pilot_valid_fraction']<1:
            raise ValueError('Missing raster evidence in Huntsville '+key)
        result[key]=record
    rasters.RAW=RAW/'rasters'
    source_url=saved['slope']['source_url']
    dem,extraction=rasters.crop_source_grid(source_url,'mrdem30-dtm-huntsville-native.tif',halo,'Huntsville10kmstudy plus1km halo; native30mgrid')
    out=RAW/'rasters/mrdem30-slope-huntsville-derived.tif'
    with rasterio.open(dem) as src:
        z=src.read(1,masked=True).filled(np.nan).astype('float64')
        slope=rasters.slope_degrees(z,abs(src.transform.a),abs(src.transform.e))
        profile=src.profile.copy();profile.update(dtype='float32',nodata=np.nan,count=1,compress='deflate',predictor=3)
        with rasterio.open(out,'w',**profile) as dst:
            dst.write(slope,1);dst.update_tags(UNITS='degrees',DERIVATION='Central finite differences on native30mMRDEM; edges/nodata-neighbour pixels excluded')
    record=copy.deepcopy(saved['slope'])
    record.update(raster=relative(out),file=relative(out),sha256=sha256(out),bytes=out.stat().st_size,
        retrieved_utc=extraction['retrieved_utc'],scope=extraction['scope'],query_bbox=list(halo),
        native_dem={'file':relative(dem),'sha256':sha256(dem),'bytes':dem.stat().st_size,**rasters.describe_raster(dem,pilot=bbox)},
        provenance=relative(out.with_suffix('.derive.json')),**rasters.describe_raster(out,pilot=bbox))
    derivation={'method':'Central finite differences at native30m projected spacing; atan(hypot(dx,dy)) in degrees; no screening slope cutoff.',
        'dem':relative(dem),'dem_sha256':sha256(dem),'raster':relative(out),'sha256':sha256(out),
        'source_url':source_url,'created_utc':utc_now()}
    write_json(out.with_suffix('.derive.json'),derivation)
    result['slope']=record
    write_json(RASTER_MANIFEST,{'snapshot_date':'2026-11-27','pilot_bbox_4326':list(bbox),'public_sources_only':True,
        'layers':result,'scope_note':'Province/nationalwind,solar,cropretained unchanged; new localterrainwindow covers Huntsville with1kmderivativehalo.','created_utc':utc_now()})
    print('Huntsville rasters ready',flush=True)


def seal_or_verify():
    """Completed regional inputs are reused byte-for-byte on future invocations."""
    if BUNDLE.exists():
        for name,expected in read_json(BUNDLE)['files'].items():
            if sha256(owned(name))!=expected:
                raise ValueError('Completed Huntsville input changed; use a new data version: '+name)
        print('Verified immutable Huntsville public-input bundle',flush=True)
        return True
    if not all(p.exists() for p in [VECTOR_MANIFEST,RASTER_MANIFEST,PREP/'preparation.json']):
        return False
    paths={p for folder in (RAW,PREP) for p in folder.rglob('*') if p.is_file()}
    paths.update([CONFIG,VECTOR_MANIFEST,RASTER_MANIFEST])
    for record in read_json(VECTOR_MANIFEST)['layers'].values():
        paths.add(owned(record['geojson']))
    for record in read_json(RASTER_MANIFEST)['layers'].values():
        paths.add(owned(record['raster']))
    receipt={'created_utc':utc_now(),'public_sources_only':True,'study_config':relative(CONFIG),
        'files':{relative(p):sha256(p) for p in sorted(paths)},
        'notes':['Local zero-feature soil/natural-heritage selections are successful publisher count/ID queries, not acquisition failures.',
                 'Agricultural designation coverage is explicitly outside the regional GGH inventory.',
                 'The built-up screen combines mapped polygons with the labelled 2021 population-centre settlement proxy; this is not exact building occupation.'],
        'main_map':check_map_unchanged()}
    write_json(BUNDLE,receipt)
    print('Sealed Huntsville public-input bundle',flush=True)
    return True


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config-only',action='store_true')
    p.add_argument('--vectors-only',action='store_true')
    p.add_argument('--rasters-only',action='store_true')
    args=p.parse_args()
    check_map_unchanged()
    if BUNDLE.exists():
        seal_or_verify()
        return
    config=configuration();print(json.dumps({'config':relative(CONFIG),'bounds':config['bounds'],'centre':config['centre']}),flush=True)
    if args.config_only:return
    if not args.rasters_only:prepare_vectors(config)
    if not args.vectors_only:prepare_rasters(config)
    seal_or_verify()
    check_map_unchanged()


if __name__=='__main__':main()
